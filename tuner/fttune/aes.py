"""AES decryption (CBC), just enough to unwrap FT Manager's newer tune files.

Python's standard library has no AES, and fttune uses nothing else. This is the plain algorithm from
FIPS 197, decryption only; it is checked against the standard's own example in the tests.
"""


def _tables():
    exp, log, x = [0] * 510, [0] * 256, 1
    for i in range(255):                                # powers of 3 in GF(2^8)
        exp[i], log[x] = x, i
        x ^= (x << 1) ^ (0x11B if x & 0x80 else 0)
        x &= 0xFF
    for i in range(255, 510):
        exp[i] = exp[i - 255]
    sbox = [0] * 256
    for value in range(256):
        inverse = exp[255 - log[value]] if value else 0
        s = inverse
        for _ in range(4):
            inverse = ((inverse << 1) | (inverse >> 7)) & 0xFF
            s ^= inverse
        sbox[value] = s ^ 0x63
    unbox = [0] * 256
    for value, s in enumerate(sbox):
        unbox[s] = value
    times = lambda a, b: exp[log[a] + log[b]] if a and b else 0
    return sbox, unbox, [[times(a, b) for b in range(256)] for a in (9, 11, 13, 14)]


_SBOX, _UNBOX, (_M9, _M11, _M13, _M14) = _tables()


def _round_keys(key):
    words = [list(key[i:i + 4]) for i in range(0, len(key), 4)]
    size, rounds = len(words), len(words) + 6
    rcon = 1
    for i in range(size, 4 * (rounds + 1)):
        word = list(words[i - 1])
        if i % size == 0:
            word = [_SBOX[b] for b in word[1:] + word[:1]]
            word[0] ^= rcon
            rcon = ((rcon << 1) ^ (0x11B if rcon & 0x80 else 0)) & 0xFF
        elif size > 6 and i % size == 4:
            word = [_SBOX[b] for b in word]
        words.append([a ^ b for a, b in zip(words[i - size], word)])
    return [sum(words[r * 4:r * 4 + 4], []) for r in range(rounds + 1)]


def _decrypt_block(block, keys):
    state = [b ^ k for b, k in zip(block, keys[-1])]
    for index in range(len(keys) - 2, -1, -1):
        # undo the row shifts and the byte substitution, add the round key, then undo the column mixing
        state = [_UNBOX[state[(column - row) % 4 * 4 + row]] for column in range(4) for row in range(4)]
        state = [b ^ k for b, k in zip(state, keys[index])]
        if index:
            mixed = []
            for c in range(0, 16, 4):
                a, b, d, e = state[c:c + 4]
                mixed += [_M14[a] ^ _M11[b] ^ _M13[d] ^ _M9[e], _M9[a] ^ _M14[b] ^ _M11[d] ^ _M13[e],
                          _M13[a] ^ _M9[b] ^ _M14[d] ^ _M11[e], _M11[a] ^ _M13[b] ^ _M9[d] ^ _M14[e]]
            state = mixed
    return bytes(state)


def decrypt_cbc(data, key, iv):
    """Undo AES in CBC mode with PKCS7 padding. ValueError if the data cannot have been made that way."""
    if len(key) not in (16, 24, 32) or len(iv) != 16 or not data or len(data) % 16:
        raise ValueError("not AES data")
    keys, previous, out = _round_keys(key), iv, bytearray()
    for start in range(0, len(data), 16):
        block = data[start:start + 16]
        out += bytes(a ^ b for a, b in zip(_decrypt_block(block, keys), previous))
        previous = block
    pad = out[-1]
    if not 1 <= pad <= 16 or out[-pad:] != bytes([pad]) * pad:
        raise ValueError("not AES data (the padding is wrong)")
    return bytes(out[:-pad])
