param(
    [int]$ProcessId = 0,
    [string]$OutputRoot = $env:USERPROFILE,
    [int]$MaxScanMB = 1536,
    [string]$ExpectedExeSHA256 = "1347287AC219A02FBB514AC89A9ED116417D279FECE63CEBBB45EFF96490E388",
    [switch]$AllowUnknownBuild,
    [switch]$NoDbidStrings
)

# Opt-in, read-only Windows runtime evidence for the RMG investigation.
# The probe opens the game with PROCESS_QUERY_INFORMATION | PROCESS_VM_READ only.
# It never writes process memory, calls game functions, injects a DLL, or changes
# the executable, archives, map, UserMODs, or the running game's state.
#
# Run while the generated map is loaded. The scan looks for the known x86
# AdvMapMonster and CBindStruct vtable values, then records only candidates that
# pass structural checks. A incomplete/limited scan is reported as such; it is
# not evidence that objects are absent.
#
# PowerShell 5.1 / .NET Framework compatible. Add-Type compiles the small C#
# reader locally; no download, package, or external tool is required.

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem

if ($MaxScanMB -lt 16 -or $MaxScanMB -gt 8192) {
    throw "MaxScanMB must be between 16 and 8192."
}
$OutputRoot = (Resolve-Path -LiteralPath $OutputRoot).Path
$processes = @()
if ($ProcessId -gt 0) {
    $processes = @(Get-Process -Id $ProcessId -ErrorAction Stop)
} else {
    $processes = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like "H5_Game*" })
}
if ($processes.Count -eq 0) {
    throw "No running H5_Game process found. Start the game and load the generated map first, or pass -ProcessId."
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outDir = Join-Path $OutputRoot "RMG_runtime_$stamp"
$null = New-Item -ItemType Directory -Force -Path $outDir

$source = @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;

public static class RmgMemoryProbe
{
    private const uint PROCESS_VM_READ = 0x0010;
    private const uint PROCESS_QUERY_INFORMATION = 0x0400;
    private const uint MEM_COMMIT = 0x1000;
    private const uint PAGE_NOACCESS = 0x01;
    private const uint PAGE_GUARD = 0x100;
    private const uint MonsterVtable = 0x00e6d5dc;
    private const uint MonsterSharedVtable = 0x00e6d5b0;
    private const uint BindingVtable = 0x00e825c4;
    private const int MonsterSize = 0x114;
    private const int BindingSize = 0x64;

    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryBasicInformation
    {
        public IntPtr BaseAddress;
        public IntPtr AllocationBase;
        public uint AllocationProtect;
        public UIntPtr RegionSize;
        public uint State;
        public uint Protect;
        public uint Type;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint access, bool inheritHandle, int processId);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool IsWow64Process(IntPtr handle, out bool wow64);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern UIntPtr VirtualQueryEx(IntPtr process, IntPtr address,
        out MemoryBasicInformation buffer, UIntPtr length);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool ReadProcessMemory(IntPtr process, IntPtr address,
        byte[] buffer, UIntPtr size, out UIntPtr read);

    private sealed class ScanState
    {
        public IntPtr Process;
        public string Directory;
        public long MaximumBytes;
        public bool DbidStrings;
        public long ScannedBytes;
        public long SkippedBytes;
        public long ReadErrors;
        public long Regions;
        public long Monsters;
        public long Bindings;
        public long DbidCount;
        public bool Truncated;
        public bool QueryFailed;
        public HashSet<long> MonsterAddresses = new HashSet<long>();
        public HashSet<long> BindingAddresses = new HashSet<long>();
        public HashSet<string> DbidAddresses = new HashSet<string>();
        public StreamWriter MonsterWriter;
        public StreamWriter BindingWriter;
        public StreamWriter DbidWriter;
    }

    private static IntPtr Address(long value)
    {
        return new IntPtr(value);
    }

    private static long AddressValue(IntPtr value)
    {
        return value.ToInt64();
    }

    private static uint U32(byte[] data, int offset)
    {
        return (uint)(data[offset] | (data[offset + 1] << 8) |
            (data[offset + 2] << 16) | (data[offset + 3] << 24));
    }

    private static float F32(byte[] data, int offset)
    {
        return BitConverter.ToSingle(data, offset);
    }

    private static string Pointer(IntPtr value)
    {
        return "0x" + value.ToInt64().ToString("x");
    }

    private static string Pointer(long value)
    {
        return "0x" + value.ToString("x");
    }

    private static string Csv(string value)
    {
        if (value == null) return "\"\"";
        return "\"" + value.Replace("\"", "\"\"") + "\"";
    }

    private static string Hex(byte[] data)
    {
        StringBuilder result = new StringBuilder(data.Length * 2);
        foreach (byte value in data) result.Append(value.ToString("x2"));
        return result.ToString();
    }

    private static bool ReadBytes(IntPtr process, long address, byte[] data)
    {
        if (address <= 0 || data.Length == 0) return false;
        UIntPtr read;
        bool ok = ReadProcessMemory(process, Address(address), data,
            new UIntPtr((uint)data.Length), out read);
        return ok && read.ToUInt64() == (ulong)data.Length;
    }

    private static string ReadString(IntPtr process, long address, int maximum)
    {
        if (address <= 0 || maximum <= 0) return "";
        int length = Math.Min(maximum, 4096);
        byte[] data = new byte[length];
        if (!ReadBytes(process, address, data)) return "";
        int end = 0;
        while (end < data.Length && data[end] != 0) end++;
        StringBuilder result = new StringBuilder(end);
        for (int i = 0; i < end; i++)
        {
            byte value = data[i];
            if (value == 9 || value == 10 || value == 13 || (value >= 0x20 && value < 0x7f))
                result.Append((char)value);
            else
                return "";
        }
        return result.ToString();
    }

    private static string VectorString(IntPtr process, byte[] data, int offset)
    {
        if (offset < 0 || offset + 12 > data.Length) return "";
        uint begin = U32(data, offset);
        uint end = U32(data, offset + 4);
        if (begin == 0 || end < begin) return "";
        long length = (long)end - begin;
        if (length <= 0 || length > 4096) return "";
        byte[] text = new byte[(int)length];
        if (!ReadBytes(process, begin, text)) return "";
        int actual = 0;
        while (actual < text.Length && text[actual] != 0) actual++;
        StringBuilder result = new StringBuilder(actual);
        for (int i = 0; i < actual; i++)
        {
            byte value = text[i];
            if (value == 9 || value == 10 || value == 13 || (value >= 0x20 && value < 0x7f))
                result.Append((char)value);
            else
                return "";
        }
        return result.ToString();
    }

    private static bool Finite(float value)
    {
        return !float.IsNaN(value) && !float.IsInfinity(value);
    }

    private static bool PlausiblePointer(uint value)
    {
        return value >= 0x10000 && value < 0x7fff0000;
    }

    private static void AddUniqueString(List<string> strings, string value)
    {
        if (string.IsNullOrEmpty(value) || value.Length > 2048) return;
        if (value.IndexOf(".xdb", StringComparison.OrdinalIgnoreCase) < 0 &&
            value.IndexOf("#xpointer", StringComparison.OrdinalIgnoreCase) < 0 &&
            value.IndexOf("AdvMap", StringComparison.OrdinalIgnoreCase) < 0 &&
            value.IndexOf("item_", StringComparison.OrdinalIgnoreCase) < 0 &&
            value.IndexOf("/", StringComparison.OrdinalIgnoreCase) < 0)
            return;
        if (!strings.Contains(value)) strings.Add(value);
    }

    private static void CollectPointerStrings(ScanState state, byte[] data,
        int[] offsets, List<string> strings)
    {
        foreach (int offset in offsets)
        {
            if (offset < 0 || offset + 4 > data.Length) continue;
            uint pointer = U32(data, offset);
            if (!PlausiblePointer(pointer)) continue;
            AddUniqueString(strings, ReadString(state.Process, pointer, 1024));
        }
    }

    private static void WriteMonster(ScanState state, long address, byte[] data, int offset)
    {
        if (address == 0 || state.MonsterAddresses.Contains(address)) return;
        if (offset + MonsterSize > data.Length) return;
        uint shared = U32(data, offset + 0x7c);
        if (!PlausiblePointer(shared)) return;
        byte[] sharedVtable = new byte[4];
        bool sharedVtableRead = ReadBytes(state.Process, shared, sharedVtable);
        // Keep the observed Shared vtable as evidence, but do not discard a
        // candidate solely because a different game build uses another Shared
        // subobject/vtable layout. The primary monster vtable and the remaining
        // structural checks still have to pass.

        uint additionalBegin = U32(data, offset + 0xe0);
        uint additionalEnd = U32(data, offset + 0xe4);
        uint additionalCap = U32(data, offset + 0xe8);
        if (additionalBegin != 0)
        {
            if (!PlausiblePointer(additionalBegin) || additionalEnd < additionalBegin ||
                additionalCap < additionalEnd || ((additionalEnd - additionalBegin) % 20) != 0 ||
                (additionalEnd - additionalBegin) / 20 > 64) return;
        }
        else if (additionalEnd != 0) return;
        if (U32(data, offset + 0x54) > 1) return;
        if (!Finite(F32(data, offset + 0x44)) || !Finite(F32(data, offset + 0x48)) ||
            !Finite(F32(data, offset + 0x4c))) return;

        state.MonsterAddresses.Add(address);
        state.Monsters++;
        byte[] raw = new byte[MonsterSize];
        Buffer.BlockCopy(data, offset, raw, 0, MonsterSize);
        List<string> strings = new List<string>();
        CollectPointerStrings(state, data, new int[] {
            offset + 0x0c, offset + 0x10, offset + 0x40, offset + 0x58,
            offset + 0x64, offset + 0x78, offset + 0x7c, offset + 0xa8,
            offset + 0xec, offset + 0xf8, offset + 0x108
        }, strings);
        byte[] sharedData = new byte[0x200];
        if (ReadBytes(state.Process, shared, sharedData))
        {
            CollectPointerStrings(state, sharedData, new int[] {
                0x00, 0x04, 0x08, 0x0c, 0x10, 0x20, 0x40, 0x7c, 0xf0
            }, strings);
        }
        string row = string.Join(",", new string[] {
            Csv(Pointer(address)), Csv(Pointer(U32(data, offset))),
            Csv(U32(data, offset + 4).ToString()), Csv(Pointer(U32(data, offset + 8))),
            Csv(Pointer(U32(data, offset + 0x0c))), Csv(Pointer(U32(data, offset + 0x10))),
            Csv(F32(data, offset + 0x44).ToString("R")),
            Csv(F32(data, offset + 0x48).ToString("R")),
            Csv(F32(data, offset + 0x4c).ToString("R")),
            Csv(F32(data, offset + 0x50).ToString("R")),
            Csv(U32(data, offset + 0x54).ToString()), Csv(Pointer(shared)),
            Csv(sharedVtableRead ? Pointer(U32(sharedVtable, 0)) : "UNREAD"),
            Csv(data[offset + 0x84].ToString()), Csv(U32(data, offset + 0x88).ToString()),
            Csv(U32(data, offset + 0x8c).ToString()), Csv(U32(data, offset + 0xd4).ToString()),
            Csv(U32(data, offset + 0xd8).ToString()), Csv(Pointer(additionalBegin)),
            Csv(Pointer(additionalEnd)), Csv(Pointer(additionalCap)),
            Csv(string.Join(" | ", strings.ToArray())), Csv(Hex(raw))
        });
        state.MonsterWriter.WriteLine(row);
    }

    private static void WriteBinding(ScanState state, long address, byte[] data, int offset)
    {
        if (address == 0 || state.BindingAddresses.Contains(address)) return;
        if (offset + BindingSize > data.Length) return;
        uint resource = U32(data, offset + 0x10);
        if (!PlausiblePointer(resource)) return;
        byte[] resourceVtable = new byte[4];
        if (!ReadBytes(state.Process, resource, resourceVtable)) return;
        string first = VectorString(state.Process, data, offset + 0x3c);
        string second = VectorString(state.Process, data, offset + 0x50);
        if (first.Length == 0 && second.Length == 0 && U32(resourceVtable, 0) != MonsterVtable) return;

        state.BindingAddresses.Add(address);
        state.Bindings++;
        byte[] raw = new byte[BindingSize];
        Buffer.BlockCopy(data, offset, raw, 0, BindingSize);
        List<string> strings = new List<string>();
        AddUniqueString(strings, first);
        AddUniqueString(strings, second);
        CollectPointerStrings(state, data, new int[] {
            offset + 0x10, offset + 0x2c, offset + 0x30, offset + 0x38
        }, strings);
        string row = string.Join(",", new string[] {
            Csv(Pointer(address)), Csv(Pointer(U32(data, offset))),
            Csv(U32(data, offset + 4).ToString()), Csv(U32(data, offset + 8).ToString()),
            Csv(Pointer(resource)), Csv(Pointer(U32(resourceVtable, 0))),
            Csv(Pointer(U32(data, offset + 0x2c))), Csv(Pointer(U32(data, offset + 0x30))),
            Csv(Pointer(U32(data, offset + 0x38))), Csv(first), Csv(second),
            Csv(data[offset + 0x5c].ToString()), Csv(data[offset + 0x5d].ToString()),
            Csv(data[offset + 0x5e].ToString()), Csv(data[offset + 0x5f].ToString()),
            Csv(data[offset + 0x60].ToString()), Csv(string.Join(" | ", strings.ToArray())),
            Csv(Hex(raw))
        });
        state.BindingWriter.WriteLine(row);
    }

    private static void ScanDbidText(ScanState state, byte[] data, long baseAddress)
    {
        if (!state.DbidStrings || state.Truncated) return;
        for (int i = 0; i + 5 <= data.Length; i++)
        {
            if (data[i] != (byte)'i' || data[i + 1] != (byte)'t' ||
                data[i + 2] != (byte)'e' || data[i + 3] != (byte)'m' ||
                data[i + 4] != (byte)'_') continue;
            int end = i;
            int limit = Math.Min(data.Length, i + 2048);
            while (end < limit && data[end] != 0 &&
                (data[end] == 9 || data[end] == 10 || data[end] == 13 ||
                 (data[end] >= 0x20 && data[end] < 0x7f))) end++;
            if (end == i) continue;
            string value = Encoding.ASCII.GetString(data, i, end - i);
            if (value.Length > 2048 || value.IndexOf("#xpointer", StringComparison.OrdinalIgnoreCase) < 0 &&
                value.IndexOf(".xdb", StringComparison.OrdinalIgnoreCase) < 0 && value.Length > 160)
                continue;
            string key = Pointer(baseAddress + i) + ":" + value;
            if (!state.DbidAddresses.Add(key)) continue;
            state.DbidCount++;
            state.DbidWriter.WriteLine(string.Join(",", new string[] {
                Csv(Pointer(baseAddress + i)), Csv(value)
            }));
            if (state.DbidCount >= 20000)
            {
                state.Truncated = true;
                return;
            }
        }
    }

    private static void ScanBuffer(ScanState state, byte[] data, long baseAddress)
    {
        for (int i = 0; i + 4 <= data.Length; i += 4)
        {
            uint value = U32(data, i);
            if (value == MonsterVtable) WriteMonster(state, baseAddress + i, data, i);
            else if (value == BindingVtable) WriteBinding(state, baseAddress + i, data, i);
        }
        ScanDbidText(state, data, baseAddress);
    }

    private static void ScanRegion(ScanState state, long baseAddress, long size)
    {
        const int chunkSize = 1024 * 1024;
        const int overlap = 0x200;
        long offset = 0;
        while (offset < size)
        {
            if (state.ScannedBytes >= state.MaximumBytes)
            {
                state.Truncated = true;
                return;
            }
            int length = (int)Math.Min((long)chunkSize, size - offset);
            length = (int)Math.Min((long)length, state.MaximumBytes - state.ScannedBytes);
            if (length <= 0)
            {
                state.Truncated = true;
                return;
            }
            byte[] data = new byte[length];
            if (ReadBytes(state.Process, baseAddress + offset, data))
            {
                state.ScannedBytes += length;
                ScanBuffer(state, data, baseAddress + offset);
            }
            else
            {
                state.ReadErrors++;
                state.SkippedBytes += length;
            }
            if (state.Truncated) return;
            if (offset + length >= size) break;
            offset += Math.Max(1, length - overlap);
        }
    }

    public static int Scan(int processId, string outputDirectory, long maximumBytes, bool includeDbidStrings)
    {
        Directory.CreateDirectory(outputDirectory);
        ScanState state = new ScanState();
        state.Directory = outputDirectory;
        state.MaximumBytes = maximumBytes;
        state.DbidStrings = includeDbidStrings;
        state.MonsterWriter = new StreamWriter(Path.Combine(outputDirectory, "monsters.csv"), false, new UTF8Encoding(true));
        state.BindingWriter = new StreamWriter(Path.Combine(outputDirectory, "bindings.csv"), false, new UTF8Encoding(true));
        state.DbidWriter = new StreamWriter(Path.Combine(outputDirectory, "dbid-strings.csv"), false, new UTF8Encoding(true));
        int result = 0;
        try
        {
            state.MonsterWriter.WriteLine("address,vtable,refcount,field08,field0c,field10,pos_x,pos_y,pos_z,rot,floor,shared,shared_vtable,custom,amount,amount2,mood,courage,additional_begin,additional_end,additional_cap,strings,raw_hex");
            state.BindingWriter.WriteLine("address,vtable,refcount04,refcount08,resource,resource_vtable,field2c,field30,field38,dbid_type,dbid_text,flags5c,flags5d,flags5e,flags5f,flags60,strings,raw_hex");
            state.DbidWriter.WriteLine("address,text");
            state.Process = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, false, processId);
            if (state.Process == IntPtr.Zero) throw new InvalidOperationException("OpenProcess read-only failed with Win32 error " + Marshal.GetLastWin32Error());
            bool wow64;
            if (!IsWow64Process(state.Process, out wow64)) throw new InvalidOperationException("IsWow64Process failed with Win32 error " + Marshal.GetLastWin32Error());
            if (!wow64)
            {
                result = 2;
                state.QueryFailed = true;
            }
            else
            {
                long address = 0;
                const long maximumAddress = 0x7fff0000;
                while (address < maximumAddress && !state.Truncated)
                {
                    MemoryBasicInformation info;
                    UIntPtr query = VirtualQueryEx(state.Process, Address(address), out info,
                        new UIntPtr((uint)Marshal.SizeOf(typeof(MemoryBasicInformation))));
                    if (query == UIntPtr.Zero)
                    {
                        state.QueryFailed = true;
                        result = 4;
                        break;
                    }
                    long baseAddress = AddressValue(info.BaseAddress);
                    long regionSize = (long)info.RegionSize.ToUInt64();
                    if (regionSize <= 0 || baseAddress < address || baseAddress + regionSize <= address)
                    {
                        state.QueryFailed = true;
                        result = 4;
                        break;
                    }
                    state.Regions++;
                    bool readable = info.State == MEM_COMMIT &&
                        (info.Protect & PAGE_NOACCESS) == 0 && (info.Protect & PAGE_GUARD) == 0;
                    if (readable) ScanRegion(state, baseAddress, regionSize);
                    address = baseAddress + regionSize;
                }
            }
        }
        catch (Exception error)
        {
            result = 5;
            state.QueryFailed = true;
            File.WriteAllText(Path.Combine(outputDirectory, "error.txt"), error.ToString(), new UTF8Encoding(true));
        }
        finally
        {
            if (state.Process != IntPtr.Zero) CloseHandle(state.Process);
            state.MonsterWriter.Dispose();
            state.BindingWriter.Dispose();
            state.DbidWriter.Dispose();
        }

        bool complete = result == 0 && !state.QueryFailed && !state.Truncated && state.ReadErrors == 0;
        if (!complete && result == 0) result = 3;
        string[] summary = new string[] {
            "pid=" + processId,
            "read_only=PROCESS_QUERY_INFORMATION|PROCESS_VM_READ",
            "scan_complete=" + complete,
            "query_failed=" + state.QueryFailed,
            "truncated=" + state.Truncated,
            "regions=" + state.Regions,
            "bytes_scanned=" + state.ScannedBytes,
            "bytes_skipped=" + state.SkippedBytes,
            "read_errors=" + state.ReadErrors,
            "monster_candidates=" + state.Monsters,
            "binding_candidates=" + state.Bindings,
            "dbid_strings=" + state.DbidCount,
            "maximum_bytes=" + state.MaximumBytes,
            "dbid_strings_enabled=" + state.DbidStrings,
            "note=Candidates are structural evidence, not proof of completeness or runtime validity."
        };
        File.WriteAllLines(Path.Combine(outputDirectory, "summary.txt"), summary, new UTF8Encoding(true));
        return result;
    }
}
'@

Add-Type -TypeDefinition $source -Language CSharp -ReferencedAssemblies System.dll,System.Core.dll

$report = @()
$report += "RMG runtime memory evidence - read-only"
$report += "Created: $(Get-Date -Format o)"
$report += "No process memory writes, game calls, DLL injection, or file modifications are performed by the probe."
$report += "A complete scan requires no query/read errors and no scan limit truncation."
$report += ""
$overall = 0
$expectedHash = if ($ExpectedExeSHA256) { $ExpectedExeSHA256.ToLowerInvariant() } else { "" }
foreach ($process in $processes) {
    $processOut = Join-Path $outDir ("pid_" + $process.Id)
    $null = New-Item -ItemType Directory -Force -Path $processOut
    $report += "Process: $($process.Id) $($process.ProcessName)"
    $actualHash = ""
    try {
        $report += "  Path: $($process.Path)"
        $actualHash = (Get-FileHash -LiteralPath $process.Path -Algorithm SHA256).Hash
        $report += "  SHA256: $actualHash"
    } catch {
        $report += "  Path/hash unavailable: $($_.Exception.Message)"
    }
    if (-not $AllowUnknownBuild -and
        (-not $actualHash -or $actualHash.ToLowerInvariant() -ne $expectedHash)) {
        $report += "  SKIP: running EXE does not match the hash-pinned Combined layout. No memory candidates were collected. Use -AllowUnknownBuild only for explicitly unvalidated evidence."
        $overall = 6
        $report += ""
        continue
    }
    if ($AllowUnknownBuild -and $actualHash.ToLowerInvariant() -ne $expectedHash) {
        $report += "  WARNING: unknown/build-mismatched EXE; vtable candidates are unvalidated evidence only."
    }
    $rc = [RmgMemoryProbe]::Scan($process.Id, $processOut, [long]$MaxScanMB * 1MB, (-not $NoDbidStrings))
    $report += "  Probe exit code: $rc (0=complete; 2=not 32-bit; 3=incomplete; 4=query failed; 5=error; 6=hash mismatch/skipped)"
    $summaryPath = Join-Path $processOut "summary.txt"
    if (Test-Path -LiteralPath $summaryPath) {
        $report += (Get-Content -LiteralPath $summaryPath | ForEach-Object { "  $_" })
    }
    if ($rc -ne 0) { $overall = $rc }
    $report += ""
}
$reportPath = Join-Path $outDir "report.txt"
$report | Out-File -LiteralPath $reportPath -Encoding UTF8
$zipPath = Join-Path $OutputRoot "RMG_runtime_$stamp.zip"
[System.IO.Compression.ZipFile]::CreateFromDirectory($outDir, $zipPath,
    [System.IO.Compression.CompressionLevel]::Optimal, $false)
"Evidence folder: $outDir"
"Report: $reportPath"
"ZIP: $zipPath"
if ($overall -ne 0) {
    Write-Warning "Runtime evidence is incomplete (exit $overall). Read report.txt and summary.txt; do not treat missing candidates as proof of absence."
}
exit $overall
