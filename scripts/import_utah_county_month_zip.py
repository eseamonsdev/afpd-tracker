#!/usr/bin/env python3
"""Inspect/import the user-provided November county ZIP without changing its bytes."""
import collections
import io
import json
import os
import pathlib
import stat
import zipfile

BUCKET = 'utah-county-radio'
ZIP_KEY = 'utah-county-site-month-zips/11.zip'
ZIP_SIZE = 17224947864
ZIP_ETAG = '6796bb1c59ab3f91a0cf62ab63dc3672-3286'
REPORT_KEY = 'utah-county-site-month-zips/11-import-inspection.json'


class S3ZipReader(io.RawIOBase):
    """Seekable, bounded-memory reader with an LRU range cache."""
    def __init__(self, client, size, block_size=8*1024*1024):
        self.client, self.size, self.block_size = client, size, block_size
        self.position = 0
        self.cache = collections.OrderedDict()
        self.bytes_fetched = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        pos = offset if whence == 0 else self.position+offset if whence == 1 else self.size+offset if whence == 2 else -1
        if pos < 0:
            raise ValueError('Invalid ZIP seek')
        self.position = pos
        return pos

    def read(self, n=-1):
        n = max(0, self.size-self.position) if n is None or n < 0 else min(n, max(0, self.size-self.position))
        parts = []
        while n:
            block = self.position // self.block_size
            if block not in self.cache:
                start = block*self.block_size
                end = min(start+self.block_size, self.size)-1
                response = self.client.get_object(Bucket=BUCKET, Key=ZIP_KEY,
                    IfMatch='"'+ZIP_ETAG+'"', Range=f'bytes={start}-{end}')
                with response['Body'] as body:
                    content = body.read()
                if len(content) != end-start+1:
                    raise ValueError('Incomplete ZIP range response')
                self.bytes_fetched += len(content)
                self.cache[block] = content
                while len(self.cache) > 3:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(block)
            content = self.cache[block]
            offset = self.position % self.block_size
            take = min(n, len(content)-offset)
            if take <= 0:
                raise ValueError('Invalid ZIP range boundary')
            parts.append(content[offset:offset+take])
            self.position += take
            n -= take
        return b''.join(parts)


def validate_entries(entries):
    names = set()
    for entry in entries:
        path = pathlib.PurePosixPath(entry.filename)
        if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename
                or '\x00' in entry.filename or entry.filename in names
                or stat.S_ISLNK(entry.external_attr >> 16)
                or entry.flag_bits & 1):
            raise ValueError('Unsafe, duplicate, encrypted, or symlink ZIP member: '+entry.filename)
        names.add(entry.filename)


def client():
    import boto3
    from botocore.config import Config
    return boto3.client('s3', endpoint_url=os.environ['UTAH_COUNTY_R2_ENDPOINT'],
        aws_access_key_id=os.environ['UTAH_COUNTY_R2_ACCESS_KEY_ID'],
        aws_secret_access_key=os.environ['UTAH_COUNTY_R2_SECRET_ACCESS_KEY'],
        region_name='auto', config=Config(connect_timeout=20, read_timeout=120,
            retries={'max_attempts':5}, max_pool_connections=16))


def inspect_zip(s3):
    head = s3.head_object(Bucket=BUCKET, Key=ZIP_KEY)
    if head['ContentLength'] != ZIP_SIZE or head['ETag'].strip('"') != ZIP_ETAG:
        raise ValueError('Source ZIP changed; stop before importing')
    reader = S3ZipReader(s3, ZIP_SIZE)
    with zipfile.ZipFile(reader) as z:
        entries = z.infolist()
        validate_entries(entries)
        counts, sizes = collections.Counter(), collections.Counter()
        top = collections.Counter()
        for e in entries:
            if e.is_dir():
                continue
            ext = pathlib.PurePosixPath(e.filename).suffix.lower() or '(no extension)'
            counts[ext] += 1
            sizes[ext] += e.file_size
            top[e.filename.split('/')[0]] += 1
        samples = []
        json_entries = [e for e in entries if e.filename.lower().endswith('.json') and e.file_size < 10*1024*1024]
        selected = json_entries[:3]
        if len(json_entries) > 3:
            selected += [json_entries[len(json_entries)//2], json_entries[-1]]
        for e in selected:
            data = json.loads(z.read(e))
            samples.append({'path':e.filename,'size':e.file_size,'data':data})
        report = dict(schema_version=1, source_bucket=BUCKET, source_key=ZIP_KEY,
            source_size=ZIP_SIZE, source_etag=ZIP_ETAG, total_entries=len(entries),
            file_counts=dict(counts), uncompressed_bytes_by_type=dict(sizes),
            top_level_counts=dict(top), first_paths=[e.filename for e in entries[:35]],
            last_paths=[e.filename for e in entries[-10:]], json_samples=samples,
            bytes_read_for_inspection=reader.bytes_fetched,
            import_state='inspection-only; no audio or daily manifests changed')
    s3.put_object(Bucket=BUCKET, Key=REPORT_KEY,
        Body=(json.dumps(report, indent=2)+'\n').encode(), ContentType='application/json')
    # Logs intentionally contain structure/counts only. Full source samples stay in R2.
    print(json.dumps({k:report[k] for k in ['source_size','total_entries','file_counts',
        'uncompressed_bytes_by_type','first_paths','last_paths','bytes_read_for_inspection']},indent=2))


def main():
    request = json.loads(pathlib.Path('data/collection-requests/utah-county-november-zip-import.json').read_text())
    if request != {'mode':'inspect','source_key':ZIP_KEY,'month':'2026-11'}:
        raise ValueError('Unexpected import request')
    inspect_zip(client())


if __name__ == '__main__':
    main()
