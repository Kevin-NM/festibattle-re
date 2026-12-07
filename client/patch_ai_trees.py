"""Tune the local battle AI bundles.

Use --profile enhanced for all five custom battle modes, or --profile standard
to restore the bundles saved before the first profile update. The profile
updates the local CDN, the cache seed, and the matching ABBM CRCs and sizes.
Use --dry to preview changes.

These bundles are Behavior Designer serialized assets served by the local
asset CDN (assets/a) and cached on device at
files/cache/caches/character/ais/<bundle>.ab.<hash>.

Individual Antenna tunables (all fixed-size scalar fields):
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
import struct
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from zlib import crc32

import UnityPy

UnityPy.config.FALLBACK_UNITY_VERSION = '2022.3.57f1'

ROOT = Path(__file__).resolve().parent.parent
CDN_ROOT = ROOT / 'data' / 'assets' / 'a'
SEED_ROOT = ROOT / 'data' / 'cache_seed'
AIS = CDN_ROOT / 'character' / 'ais'
CACHE_SEED = SEED_ROOT / 'character' / 'ais'
STANDARD_BACKUP = ROOT / 'work' / 'custom_battle' / 'cpu_ai_standard'
ANTENNA_BACKUP = ROOT / 'work' / 'custom_battle' / 'ai_backup'
FIND_TARGETS = 1061766613032738812   # Conditional: count X enemies in sphere
FIND_TARGET = -1751599730632508111   # Search nearest character
CHASE_TARGET = -8398086122322671883  # Cannon Escort character combat subtree
ANTENNA_TREES = tuple(str(200 + cid) for cid in (1, 3, 5, 19, 22, 25, 32, 37))
CANNON_COMBAT_TREES = (
    '401_akagami_rank', '403_charlotte_rank', '405_soara_rank', '419_vivi_rank',
    '422_arthur_rank', '425_oragon_rank', '432_laplace_rank', '437_excalibur_rank',
)
PROFILE_TREES = ('002', '002_secondhalf', '003', *ANTENNA_TREES, *CANNON_COMBAT_TREES)


def enhance_node(tree, *, antenna, cannon):
    script = tree['m_Script']['m_PathID']
    if cannon and script == CHASE_TARGET and not tree['m_isAvoidAttackArea']:
        tree['m_isAvoidAttackArea'] = 1
        return 'avoid attack areas while chasing'
    if (not cannon and script == FIND_TARGET and tree['m_targetTeamType'] == 0
            and tree['m_targetType'] == 1 and not tree['m_ignoreAttackTargetable']
            and 10 <= tree['m_distance'] <= 20):
        distance = tree['m_distance']
        tree['m_distance'] = distance * 1.25
        return f'enemy search {distance:g}->{tree["m_distance"]:g}'
    if (antenna and script == FIND_TARGETS and tree['m_selectTeamType'] == 2
            and tree['m_searchTargetType'] == 1 and not tree['m_Reverse']):
        shape = next(item for item in tree['references']['RefIds']
                     if item['rid'] == tree['m_searchPrimitive']['rid'])
        if shape['type']['class'] == 'Sphere' and shape['data']['Range'] == 10:
            shape['data']['Range'] = 12.5
            return 'nearby enemy detection 10->12.5'
    return None


def enhance_bundle(data, stem):
    env = UnityPy.load(data)
    expected = {}
    changes = []
    for obj in env.objects:
        if obj.type.name != 'MonoBehaviour':
            continue
        tree = obj.read_typetree()
        change = enhance_node(tree, antenna=stem in ANTENNA_TREES, cannon=stem in CANNON_COMBAT_TREES)
        if change:
            obj.save_typetree(tree)
            changes.append(change)
        expected[obj.path_id] = tree
    if not changes:
        raise ValueError(f'{stem}: standard backup has no matching AI parameters to tune')
    result = env.file.save(packer='lz4')
    actual = {obj.path_id: obj.read_typetree() for obj in UnityPy.load(result).objects
              if obj.type.name == 'MonoBehaviour'}
    if actual != expected:
        raise ValueError(f'{stem}: AI data changed after saving the bundle')
    return result, changes


def replace_bytes(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def manifest_record(version, bundle):
    # These UnityFS bundles each contain a single serialized file. Unity
    # checks its uncompressed CRC, while the manifest size is for the bundle.
    (serialized,) = UnityPy.load(bundle).file.files.values()
    return bytes.fromhex(version) + struct.pack('<IQ', crc32(serialized.reader.bytes), len(bundle))


def update_manifest(data, records):
    if not data.startswith(b'ABBM'):
        raise ValueError('Invalid Unity asset manifest')
    for backup_records, desired in records:
        version = desired[:16]
        offset = data.find(version)
        if (offset < 0 or data.find(version, offset + len(version)) >= 0
                or data[offset:offset + len(desired)] not in backup_records):
            raise ValueError(f'Unexpected manifest record for {version.hex()}')
        data = data[:offset] + desired + data[offset + len(desired):]
    return data


def apply_profile(profile, dry):
    backups = {}
    updates = []
    records = []
    for stem in PROFILE_TREES:
        paths = list(AIS.glob(f'chr_bbt_{stem}_' + '[0-9a-f]' * 32 + '.ab'))
        if len(paths) != 1:
            raise ValueError(f'{stem}: expected one local CDN bundle, found {len(paths)}')
        cdn = paths[0]
        version = cdn.stem.rsplit('_', 1)[1]
        seed = CACHE_SEED / f'chr_bbt_{stem}.ab.{version}'
        backup = STANDARD_BACKUP / cdn.name
        current = cdn.read_bytes()
        seed_data = seed.read_bytes()
        if backup.exists():
            standard = backup.read_bytes()
        elif profile == 'enhanced' and current == seed_data:
            standard = current
            backups[backup] = standard
        else:
            raise ValueError(f'{stem}: standard backup required or CDN and seed differ')
        enhanced, changes = enhance_bundle(standard, stem)
        if current not in (standard, enhanced) or seed_data not in (standard, enhanced):
            raise ValueError(f'{stem}: local files were edited outside this profile')
        desired = enhanced if profile == 'enhanced' else standard
        standard_record = manifest_record(version, standard)
        enhanced_record = manifest_record(version, enhanced)
        known_records = {standard_record, enhanced_record}
        # The first antenna tuning predates the profile and retained the
        # shipped record. Its original bundles have their own backups.
        original = ANTENNA_BACKUP / cdn.name
        if stem in ANTENNA_TREES and original.is_file():
            known_records.add(manifest_record(version, original.read_bytes()))
        records.append((known_records, enhanced_record if profile == 'enhanced' else standard_record))
        for path, data in ((cdn, current), (seed, seed_data)):
            if data != desired:
                updates.append((path, desired))
        print(f'{stem}: {", ".join(changes) if profile == "enhanced" else "standard AI"}')
    manifests = list((CDN_ROOT / '__manifests').glob('manifest_*.abbm'))
    if len(manifests) != 1:
        raise ValueError(f'Expected one local CDN manifest, found {len(manifests)}')
    cdn_manifest = manifests[0]
    version = cdn_manifest.stem.removeprefix('manifest_')
    seed_manifest = SEED_ROOT / '__manifests' / f'manifest.abbm.{version}'
    for path in (cdn_manifest, seed_manifest):
        current = path.read_bytes()
        patched = update_manifest(current, records)
        if current != patched:
            updates.append((path, patched))
    if not dry:
        if backups:
            STANDARD_BACKUP.mkdir(parents=True, exist_ok=True)
        for path, data in backups.items():
            replace_bytes(path, data)
        for path, data in updates:
            replace_bytes(path, data)
    print(f'{len(PROFILE_TREES)} bundles verified, {len(updates)} files {"to update" if dry else "updated"}')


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
    ap.add_argument('--profile', choices=('standard', 'enhanced'))
    ap.add_argument('--engage-count', type=int)
    ap.add_argument('--search-radius', type=float)
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--restore', action='store_true')
    args = ap.parse_args()
    if args.profile:
        if args.engage_count is not None or args.search_radius is not None or args.restore:
            ap.error('--profile cannot be combined with the Antenna tunables or --restore')
        try:
            apply_profile(args.profile, args.dry)
        except (OSError, ValueError) as exc:
            ap.error(str(exc))
        return
    if not (args.engage_count or args.search_radius or args.restore):
        ap.error('give --profile, --engage-count, --search-radius or --restore')

    backup = ANTENNA_BACKUP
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
