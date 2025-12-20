import argparse
import json
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


ROOT = Path(__file__).resolve().parents[1]
MIND_DIR = ROOT / "mind"
NODES_DIR = MIND_DIR / "nodes"
EDGES_DIR = MIND_DIR / "edges"
INBOX_DIR = MIND_DIR / "inbox"
TREES_DIR = MIND_DIR / "trees"
BUILD_DIR = ROOT / "build"
CLEANUP_DIR = MIND_DIR / "cleanup"
WIPE_LOG = CLEANUP_DIR / "wipe_log.jsonl"


@dataclass
class Target:
    path: Path
    kind: str


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    suffix = uuid.uuid4().hex[:6]
    return path.with_name(f"{path.name}_{suffix}")


def write_log(entry: Dict[str, object]) -> None:
    CLEANUP_DIR.mkdir(parents=True, exist_ok=True)
    with WIPE_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=True) + "\n")


def collect_targets(include_build: bool) -> List[Target]:
    targets = [
        Target(NODES_DIR, "dir"),
        Target(EDGES_DIR, "dir"),
        Target(INBOX_DIR, "dir"),
        Target(TREES_DIR, "dir"),
    ]
    if include_build:
        targets.append(Target(BUILD_DIR, "dir"))
    return targets


def backup_targets(targets: List[Target], backup_dir: Path) -> List[Dict[str, str]]:
    moved: List[Dict[str, str]] = []
    backup_dir.mkdir(parents=True, exist_ok=True)
    for target in targets:
        path = target.path
        if not path.exists():
            continue
        rel = path.relative_to(ROOT)
        dest = unique_path(backup_dir / rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(dest))
        moved.append({"path": str(rel), "backup_path": str(dest)})
    return moved


def delete_targets(targets: List[Target]) -> List[Dict[str, str]]:
    deleted: List[Dict[str, str]] = []
    for target in targets:
        path = target.path
        if not path.exists():
            continue
        rel = path.relative_to(ROOT)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        deleted.append({"path": str(rel)})
    return deleted


def recreate_structure(include_build: bool) -> None:
    for path in (NODES_DIR, EDGES_DIR, INBOX_DIR, TREES_DIR):
        path.mkdir(parents=True, exist_ok=True)
    if include_build:
        BUILD_DIR.mkdir(parents=True, exist_ok=True)


def run_wipe(args: argparse.Namespace) -> None:
    targets = collect_targets(include_build=not args.keep_build)
    existing = [target for target in targets if target.path.exists()]

    if not existing:
        print("Nothing to wipe.")
        return

    if args.dry_run:
        for target in existing:
            rel = target.path.relative_to(ROOT)
            print(f"[dry-run] Would remove {rel}")
        return

    if not args.yes:
        raise SystemExit("Refusing to wipe without --yes.")

    backup_dir: Optional[Path] = None
    moved: List[Dict[str, str]] = []
    deleted: List[Dict[str, str]] = []

    if args.hard_delete:
        deleted = delete_targets(existing)
    else:
        backup_dir = Path(args.backup_dir) if args.backup_dir else default_backup_dir()
        moved = backup_targets(existing, backup_dir)

    recreate_structure(include_build=not args.keep_build)

    log_entry = {
        "id": f"wipe_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}",
        "ts": now_iso(),
        "action": "wipe_graph",
        "operator": "manual",
        "hard_delete": args.hard_delete,
        "backup_dir": str(backup_dir) if backup_dir else None,
        "items_moved": moved,
        "items_deleted": deleted,
        "keep_build": args.keep_build,
    }
    write_log(log_entry)

    print("Graph wiped.")
    if backup_dir:
        print(f"Backup: {backup_dir}")
    print(f"Log: {WIPE_LOG}")


def default_backup_dir() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return CLEANUP_DIR / f"wipe_backup_{stamp}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Wipe the entire graph (nodes, edges, inbox, trees).")
    parser.add_argument("--yes", action="store_true", help="Confirm destructive action.")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be removed.")
    parser.add_argument("--hard-delete", action="store_true", help="Delete without backup.")
    parser.add_argument("--backup-dir", help="Custom backup directory.")
    parser.add_argument("--keep-build", action="store_true", help="Preserve build artifacts.")
    args = parser.parse_args()

    run_wipe(args)


if __name__ == "__main__":
    main()
