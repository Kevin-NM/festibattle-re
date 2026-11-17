"""Patch Antenna-mode AI behaviour bundles (chr_bbt_2NN) in place.

These bundles are Behavior Designer serialized assets served by the local
asset CDN (assets/a) and cached on device at
files/cache/caches/character/ais/<bundle>.ab.<hash>.

Tunables (all fixed-size scalar fields, so the bundle size stays close):
  --engage-count N   FindTargets condition (script 1061766613032738812)
                     m_targetCount: how many nearby enemies trigger the
                     "fight" branch in the attack routes. Default 2 in the
                     shipped tree; 1 makes CPUs engage any single enemy.
  --search-radius R  optional override of m_distance on the active-target
                     search task (-1751599730632508111).

The bundle keeps its original file name (asset version hash); the local CDN
serves the patched bytes and the device cache is replaced separately.
"""
import argparse
import shutil
import sys
from pathlib import Path

import UnityPy

UnityPy.config.FALLBACK_UNITY_VERSION = '2022.3.57f1'

ROOT = Path(__file__).resolve().parent.parent
AIS = ROOT / 'assets' / 'a' / 'character' / 'ais'
FIND_TARGETS = 1061766613032738812   # Conditional: count X enemies in sphere
FIND_TARGET = -1751599730632508111   # Search nearest character


def patch_bundle(path, engage_count=None, search_radius=None, dry=False):
    env = UnityPy.load(str(path))
    changed = []
    for obj in env.objects:
        if obj.type.name != 'MonoBehaviour':
            continue
        try:
            tree = obj.read_typetree()
        except Exception:
            continue
        sid = tree.get('m_Script', {}).get('m_PathID')
        if engage_count is not None and sid == FIND_TARGETS:
            old = tree.get('m_targetCount')
            if old != engage_count:
                tree['m_targetCount'] = engage_count
                obj.save_typetree(tree)
                changed.append(f'targetCount {old}->{engage_count}')
        elif search_radius is not None and sid == FIND_TARGET:
            old = tree.get('m_distance')
            if old != search_radius:
                tree['m_distance'] = search_radius
                obj.save_typetree(tree)
                changed.append(f'distance {old}->{search_radius}')
    if dry or not changed:
        return changed
    data = env.file.save(packer='lz4')
    path.write_bytes(data)
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--engage-count', type=int)
    ap.add_argument('--search-radius', type=float)
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--restore', action='store_true')
    args = ap.parse_args()
    if not (args.engage_count or args.search_radius or args.restore):
        ap.error('give --engage-count, --search-radius or --restore')

    backup = ROOT / 'work' / 'custom_battle' / 'ai_backup'
    bundles = sorted(AIS.glob('chr_bbt_2*.ab'))
    if not bundles:
        sys.exit('no antenna AI bundles found')
    for path in bundles:
        if args.restore:
            src = backup / path.name
            if not src.exists():
                print(f'{path.name}: no backup, skipped')
                continue
            shutil.copy2(src, path)
            print(f'{path.name}: restored')
            continue
        changed = patch_bundle(path, args.engage_count, args.search_radius, args.dry)
        print(f'{path.name}: {"dry " if args.dry else ""}{changed or "unchanged"}')


if __name__ == '__main__':
    main()
