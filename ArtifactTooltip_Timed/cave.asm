; Pioneer 3.1.7 artifact RMB tooltip experiment.
; Assemble at 0x11d9000 with Keystone x86-32 (Intel syntax).
; Entry is called from 0x4ed7d4 with the original 0xca6f70 stack argument.
; ECX = artifact wrapper; [esp+4] = original output-local argument.
; Returns the original tooltip in EAX and preserves the original ret 4 contract.

hook:
    push ebp
    mov ebp, esp
    push ebx
    push esi
    push edi
    ; 0x38 keeps the original builder's entry ESP modulo 16 identical to
    ; the unhooked map call site while leaving room for value + 16 wchars.
    sub esp, 0x38

    ; Run the untouched shared builder exactly once.
    mov ebx, ecx
    push dword ptr [ebp+8]
    mov ecx, ebx
    call 0xca6f70
    mov edi, eax
    test edi, edi
    jz done

    ; Existing accessor performs artifact-ID validation and returns
    ; record+0x40 (HeroStatsModif). Relative to that returned pointer the
    ; six ints are +0x04..+0x18 (absolute record+0x44..+0x58), in record
    ; order Attack, Defence, Knowledge, SpellPower, Morale, Luck.
    mov ecx, ebx
    call 0xca63b0
    mov esi, eax
    xor ebx, ebx

stat_loop:
    cmp ebx, 6
    jge done
    mov eax, [ebx*4 + stat_offsets]
    mov ecx, [esi+eax]
    test ecx, ecx
    jz next_stat
    mov [ebp-0x10], ecx

    ; Append a separator only when the destination is nonempty. This keeps
    ; an originally empty description from gaining a leading blank line.
    lea ecx, [edi+0x18]
    mov eax, [ecx]
    cmp eax, [ecx+4]
    je no_newline
    mov eax, newline
    push eax
    call 0x4ed810

no_newline:
    ; UIGameRoot ID array: 12-byte narrow-string objects at 0xfd9990.
    ; Display order is Attack, Defence, SpellPower, Knowledge, Morale, Luck.
    imul ecx, ebx, 12
    add ecx, 0xfd9990
    call 0x7c3f50
    push eax
    lea ecx, [edi+0x18]
    call 0x4ed7f0

    mov eax, colon_space
    push eax
    lea ecx, [edi+0x18]
    call 0x4ed810

    cmp dword ptr [ebp-0x10], 0
    jle no_plus
    mov eax, plus_sign
    push eax
    lea ecx, [edi+0x18]
    call 0x4ed810

no_plus:
    ; MSVCR71!_itow(value, buffer, 10), cdecl; 16 wchar buffer is enough
    ; for every signed 32-bit value including the terminator.
    push 10
    lea eax, [ebp-0x30]
    push eax
    push dword ptr [ebp-0x10]
    call dword ptr [0xe0a33c]
    add esp, 0x0c

    lea eax, [ebp-0x30]
    push eax
    lea ecx, [edi+0x18]
    call 0x4ed810

next_stat:
    inc ebx
    jmp stat_loop

done:
    mov eax, edi
    add esp, 0x38
    pop edi
    pop esi
    pop ebx
    pop ebp
    ret 4

; Read-only data in the new executable section.
newline:       .byte 0x0a, 0x00, 0x00, 0x00
colon_space:   .byte 0x3a, 0x00, 0x20, 0x00, 0x00, 0x00
plus_sign:     .byte 0x2b, 0x00, 0x00, 0x00
; Offsets relative to the accessor's record+0x40 return value, in display
; order (not XML/record order). Absolute record offsets are +0x40 larger.
stat_offsets:  .long 0x04, 0x08, 0x10, 0x0c, 0x14, 0x18
