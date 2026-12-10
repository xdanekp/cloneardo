"""Run historical benchmarks from a complete, isolated Git snapshot."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def snapshot(revision):
    try:
        commit = subprocess.check_output(['git', 'rev-parse', '--verify', f'{revision}^{{commit}}'],
                                         cwd=ROOT, text=True, stderr=subprocess.PIPE).strip()
        archive = subprocess.check_output(['git', 'archive', '--format=tar', commit], cwd=ROOT)
    except subprocess.CalledProcessError as exc:
        raise ValueError(f'Baseline revision {revision!r} is unavailable. Supply an existing --baseline-ref from git log.') from exc
    with tempfile.TemporaryDirectory(prefix='cloneardo-baseline-') as folder:
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            source.extractall(folder, filter='data')
        yield Path(folder), commit


def historical_analysis(revision, reference, reads_path, form):
    with snapshot(revision) as (root, commit):
        inputs = root / '_benchmark_inputs.json'
        inputs.write_text(json.dumps({'reference': reference, 'reads': str(Path(reads_path).resolve()), 'form': form}), encoding='utf-8')
        script = '''
import hashlib,json,time
from pathlib import Path
import app
x=json.loads(Path('_benchmark_inputs.json').read_text(encoding='utf-8'))
started=time.perf_counter()
with app.app.app_context():
    response=app.app.make_response(app.run_analysis(x['reference'],x['form'].get('guide',''),Path(x['reads']).read_text(encoding='utf-8'),x['form']))
    result=response.get_json()
sources={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path('.').glob('*.py')}
print(json.dumps({'status':response.status_code,'result':result,'seconds':time.perf_counter()-started,'source_sha256':sources}))
'''
        report = json.loads(subprocess.check_output([sys.executable, '-c', script], cwd=root, text=True))
        report['revision'] = commit
        return report
