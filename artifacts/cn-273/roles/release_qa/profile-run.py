"""Run installed wheels against an old profile; back up, upgrade a copy, revert client, restore."""
from pathlib import Path
import json
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import HERE, SITE, Gate, sha

kit, qa, label = sys.argv[1:]
g = Gate(qa, kit, label)
root = g.qa / label
root.mkdir()
for name in ('old', 'new'):
    assert json.loads((HERE/f'optional-{name}/result.json').read_bytes())['ok']
g.status(profile_script=sha(HERE/'profile.py'))


def run(stage):
    python = g.qa/('new' if stage == 'upgrade' else 'old')/'Scripts/python.exe'
    return json.loads(g.run(stage, [python, *SITE[1:], HERE/'profile.py', stage, g.kit, g.logs], cwd=root))


original = run('seed')
pristine = sha(root/'seed.db')
backup = sha(root/'backup.db')
assert not (root/'seed.db-wal').exists() or not (root/'seed.db-wal').stat().st_size
shutil.copyfile(root/'seed.db', root/'work.db')
assert sha(root/'work.db') == pristine
g.status(pristine=pristine, backup=backup, work_copy_matches=True)
upgraded = run('upgrade')
assert original['after'] == upgraded['before']
assert set(upgraded['rejected']) == {k+suffix for k in ('map', 'limit', 'watch', 'donor')
                                       for suffix in ('', '-stamp')}
g.status(after_write=sha(root/'work.db'), stale_rejections=upgraded['rejected'])
assert sha(root/'work.db') != pristine
reread = run('old-reader')
assert reread['before'] == upgraded['after']
assert reread['note_rank']['snapshot'] == upgraded['withdrawn']['snapshot']
assert sha(root/'backup.db') == backup
shutil.copyfile(root/'backup.db', root/'restore.db')
assert sha(root/'restore.db') == backup
restored = run('restore')
# SQLite backup to a fresh DB may replace the internal schema cookie. Verify actual DDL,
# application schema number, complete logical dump and audit anchor rather than this cookie.
for key in ('audit', 'ddl_sha256', 'logical'):
    assert restored['after'][key] == original['before'][key]
assert restored['after']['schema'][0] == original['before']['schema'][0]
assert sha(root/'restore.db') == backup
for goal in ('note_rank', 'score', 'one_probe'):
    assert restored[goal] == original[goal]
    assert original[goal]['snapshot'] == upgraded[goal]['snapshot']
assert sha(root/'seed.db') == pristine and sha(root/'backup.db') == backup
pages = [p for item in (original, upgraded, reread, restored) for p in item['pages']]
g.status(ok=True, total_pages=len(pages), max_bytes=max(p['bytes'] for p in pages),
         backup_restored=True, logical_rollback=restored['after'], new_data_read_by_old=reread['after'])
