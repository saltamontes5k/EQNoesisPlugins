import struct
import zlib
import io


def _crc_table():
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else (c << 1)
        table.append(c & 0xFFFFFFFF)
    return table


_CRC_TABLE = _crc_table()


def filename_crc(name):
    """The CRC a PFS entry stores for a file name.

    Non-reflected CRC-32 over the lower-case name plus its terminating null
    (Blockeeeworldz' pfs.name_crc; checked against every entry of every
    archive in the client - 3,805 of 3,806 archives list their names in
    data-offset order, so CRC lookup and position agree except where the name
    table has an entry with no data, e.g. eye_chr.s3d).
    """
    crc = 0
    for b in name.lower().encode('latin-1') + b'\x00':
        crc = ((crc << 8) ^ _CRC_TABLE[((crc >> 24) ^ b) & 0xFF]) & 0xFFFFFFFF
    return crc


class PfsFile(object):
    __slots__ = ('crc', 'size', 'offset', 'data', 'name', 'raw_blocks')

    def __init__(self, crc=0, size=0, offset=0, data=b'', name='', raw_blocks=b''):
        self.crc = crc
        self.size = size
        self.offset = offset
        self.data = data
        self.name = name
        # The original zlib block chain, kept so unchanged files can be
        # written back byte-for-byte instead of being recompressed.
        self.raw_blocks = raw_blocks

    def get_name(self):
        return self.name

    def get_data(self):
        return self.data

    def get_size(self):
        return self.size


class PfsArchive(object):
    def __init__(self):
        self.files = []
        self.file_names = {}
        self.has_wld = False
        self.version = 0

    @staticmethod
    def from_bytes(data):
        archive = PfsArchive()
        archive._parse(data)
        return archive

    def get_file(self, name):
        lower_name = name.lower()
        for f in self.files:
            if f.name.lower() == lower_name:
                return f.data
        return None

    def get_file_names(self):
        return [f.name for f in self.files]

    def has_file_containing(self, substring):
        lower = substring.lower()
        for f in self.files:
            if lower in f.name.lower():
                return True
        return False

    def _parse(self, data):
        stream = io.BytesIO(data)
        stream_len = len(data)

        directory_offset = struct.unpack('<i', stream.read(4))[0]
        _magic = stream.read(4)  # "PFS "
        pfs_version = struct.unpack('<i', stream.read(4))[0]
        self.version = pfs_version
        self.raw_header = data[:12]
        self.directory_offset = directory_offset
        self.entries = []
        self.names_raw_blocks = b''
        self.names_size = 0
        self.names_crc = 0
        self.names_data = b''
        self.footer = b''

        stream.seek(directory_offset)
        file_count = struct.unpack('<i', stream.read(4))[0]

        file_names = []

        for i in range(file_count):
            crc = struct.unpack('<I', stream.read(4))[0]
            offset = struct.unpack('<I', stream.read(4))[0]
            size = struct.unpack('<I', stream.read(4))[0]

            if offset > stream_len:
                continue

            cached_pos = stream.tell()

            stream.seek(offset)
            inflated_size = 0
            file_bytes = bytearray()

            while inflated_size < size:
                deflated_length = struct.unpack('<I', stream.read(4))[0]
                inflated_length = struct.unpack('<I', stream.read(4))[0]

                if deflated_length >= stream_len:
                    break

                compressed_bytes = stream.read(deflated_length)
                try:
                    inflated_bytes = zlib.decompress(compressed_bytes)
                except zlib.error:
                    break

                file_bytes.extend(inflated_bytes)
                inflated_size += inflated_length

            file_data = bytes(file_bytes[:size])
            raw_blocks = data[offset:stream.tell()]
            self.entries.append((crc, offset, size, None))

            if crc == 0x61580AC9 or (crc == 0xFFFFFFFF and len(file_names) == 0):
                self.names_raw_blocks = raw_blocks
                self.names_size = size
                self.names_crc = crc
                self.names_data = file_data
                dict_stream = io.BytesIO(file_data)
                filename_count = struct.unpack('<I', dict_stream.read(4))[0]
                for j in range(filename_count):
                    name_len = struct.unpack('<I', dict_stream.read(4))[0]
                    name_bytes = dict_stream.read(name_len)
                    name = name_bytes.rstrip(b'\x00').decode('latin-1', errors='replace')
                    file_names.append(name)
                stream.seek(cached_pos)
                continue

            f = PfsFile(crc=crc, size=size, offset=offset, data=file_data,
                        raw_blocks=raw_blocks)
            self.files.append(f)
            self.entries[-1] = (crc, offset, size, f)
            stream.seek(cached_pos)

        dir_end = directory_offset + 4 + file_count * 12
        self.footer = data[dir_end:]
        self.files.sort(key=lambda f: f.offset)

        # Names usually pair with the data entries in data-offset order, but a
        # name table can list an entry whose data is missing (eye_chr.s3d:
        # two names, one entry), which shifts every name after it. Resolve by
        # the CRC each entry stores first and fall back to the order.
        by_crc = {}
        for name in file_names:
            by_crc.setdefault(filename_crc(name), name)

        for i, f in enumerate(self.files):
            if pfs_version == 0x10000:
                f.name = '%08X.bin' % f.crc
            elif pfs_version == 0x20000:
                name = by_crc.get(f.crc)
                if name is None and i < len(file_names):
                    name = file_names[i]
                if name is not None:
                    f.name = name
                    self.file_names[name.lower()] = f
                    if name.lower().endswith('.wld'):
                        self.has_wld = True

    def write(self, path, changes=None):
        """Write the archive, optionally replacing files by lowercase name.

        Unchanged entries reuse their original compressed block chain, so a
        no-change write is byte-for-byte identical to the source archive.
        """
        changes = changes or {}
        out = bytearray(self.raw_header)
        struct.pack_into('<i', out, 0, 0)
        # The directory is CRC-sorted, but the data blocks live in offset
        # order. Keep both orders distinct or every offset shifts.
        new_offsets = [0] * len(self.entries)
        new_sizes = [0] * len(self.entries)
        for i in sorted(range(len(self.entries)), key=lambda k: self.entries[k][1]):
            crc, old_offset, old_size, f = self.entries[i]
            if f is None:
                raw = self.names_raw_blocks
                size = self.names_size
            else:
                key = (f.name or '').lower()
                if key in changes:
                    blob = bytes(changes[key])
                    raw = _compress_blocks(blob)
                    size = len(blob)
                else:
                    raw = f.raw_blocks
                    size = f.size
            new_offsets[i] = len(out)
            new_sizes[i] = size
            out.extend(raw)
        struct.pack_into('<i', out, 0, len(out))
        new_entries = [(entry[0], new_offsets[i], new_sizes[i])
                       for i, entry in enumerate(self.entries)]
        out.extend(struct.pack('<i', len(new_entries)))
        for entry in new_entries:
            out.extend(struct.pack('<III', *entry))
        out.extend(self.footer)
        with open(path, 'wb') as handle:
            handle.write(bytes(out))
        return len(out)


def _compress_blocks(data):
    """zlib block chain: 8-byte (compressed, inflated) header per 8192 bytes."""
    out = bytearray()
    for i in range(0, len(data), 8192) or [0]:
        chunk = data[i:i + 8192]
        zipped = zlib.compress(chunk, 9)
        out.extend(struct.pack('<II', len(zipped), len(chunk)))
        out.extend(zipped)
    return bytes(out)
