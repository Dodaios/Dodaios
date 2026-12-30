"""Which programs erase a disk, and which only look at one.

``command_limits`` asks this for each program of a shell line. A program nobody listed that
is handed a disk counts, unless it is known to leave the disk as it is.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from .command_impact import READ, _classify_call, without_redirects, written

#: A whole disk or a partition, not a file on it, also as ``of=/dev/sda``.
_DISK: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:-{0,2}[a-z][\w-]*=)?(?:/dev/(?:(?:[shv]|xv)d[a-z?*\[]|(?:nvme|mmcblk|r?disk)[\d?*\[]"
    r"|mapper/|disk/)\S*|[\\/]{2}[.?][\\/]physicaldrive\d+)"
)
#: Programs that only look at a disk they are given, or put it to use, next to those
#: ``command_impact`` rates as reading.
_DISK_READERS: Final[frozenset[str]] = frozenset(
    "lsblk blkid mount umount findmnt udevadm udisksctl smartctl eject partprobe swapon swapoff "
    "fsck e2fsck xfs_info dumpe2fs pvs pvdisplay lvs lvdisplay vgs vgdisplay iostat lsof fuser "
    "readlink realpath od hexdump strings cmp diff pv rg awk md5sum sha1sum sha256sum "
    "test [ [[ export declare local readonly set read".split()
)
#: Programs that do both, with the options and subcommands that only look; an empty one
#: where the bare call does.
_DISK_LOOKS: Final[dict[str, re.Pattern[str]]] = {
    program: re.compile(looks)
    for program, looks in {
        "fdisk": "-[lxu]+|--list|-o|[A-Z][\\w,-]*",
        "sfdisk": "-[ldJs]|--(?:list|dump|json|show-size)",
        "gdisk": "-l",
        "sgdisk": "-[pivO]|--(?:print|info.*|verify)",
        "parted": "-[lsm]|--(?:list|script|machine)|print|free|unit|[kKMGT]i?B|s|%",
        "partx": "-s|--show",
        "wipefs": "(?:-[nJOp]+|--(?:no-act|json|parsable))?",
        "blockdev": "--(?:get.*|report|rereadpt|flushbufs)",
        "xxd": "(?:-[^r]*)?",
        "hdparm": "(?:-[tTIigCv]+)?",
        "nvme": "list|.*-log|id-.*|get-.*|show-.*",
        "cryptsetup": "luksDump|isLuks|luksUUID|status|open|luksOpen|close|luksClose",
        "mdadm": "-[DEQ]|--(?:detail|examine|query|scan)",
        "tune2fs": "-l",
        "resize2fs": "-P",
        "e2label": "",
        "badblocks": "(?:-[sv]+)?",
        "btrfs": "filesystem|device|inspect-internal|show|usage|df|stats|dump-super",
        "hdiutil": "detach|attach|info|imageinfo|-.*",
    }.items()
}
#: Programs that write to the disk they are handed, and those that erase one when they are
#: told so (an empty pattern: whatever they are told).
_DISK_WRITERS: Final[frozenset[str]] = frozenset(
    "dd cp tee shred truncate wipefs fdisk sfdisk gdisk sgdisk parted mkswap".split()
)
_DISK_ERASERS: Final[dict[str, re.Pattern[str]]] = {
    program: re.compile(told, re.I)
    for program, told in {
        "diskutil": "(?:erase|zero|random|secureerase|partition|delete).*",
        "wipefs": "-[a-z]*[ao].*|--(?:all|offset).*",
        "sgdisk": "-Z.*|--zap.*",
        "parted": "mklabel",
        "hdparm": "--security-erase.*",
        "nvme": "format|sanitize",
        "sfdisk": "--(?:delete|wipe).*",
        "cryptsetup": "luksFormat|luksErase|erase",
        "zpool": "destroy",
        "zfs": "destroy",
        **dict.fromkeys(
            "blkdiscard mke2fs lvremove vgremove pvremove clear-disk format-volume "
            "initialize-disk remove-partition".split(),
            "",
        ),
    }.items()
}


def uses_a_disk(name: str, words: Sequence[str]) -> str:
    """Whether a call erases a disk (``disk_wipe``), or hands one to a program nobody knows
    to leave it as it is (``disk_access``)."""
    args = without_redirects(words)[1:]
    told = _DISK_ERASERS.get("mke2fs" if name.startswith("newfs") else name)
    if any(map(_DISK.fullmatch, written(words))) or (
        told is not None and (not told.pattern or any(map(told.fullmatch, args)))
    ):
        return "disk_wipe"
    looked_at = args[:-1] if name == "cp" else [a for a in args if a[:3] == "if="]
    given = [a for a in args if _DISK.fullmatch(a) and a not in looked_at]
    if not given or name in _DISK_READERS or _only_looks(name, args, given):
        return ""
    return "disk_wipe" if name in _DISK_WRITERS else "disk_access"


def _only_looks(name: str, args: Sequence[str], given: Sequence[str]) -> bool:
    if name not in _DISK_LOOKS:
        return _classify_call([name, *args])[0] == READ
    told = [a for a in args if a not in given]
    if name in ("nvme", "cryptsetup"):  # the subcommand says it, whatever its options
        told = [w for w in told if w[:1] != "-"][:1] or told
    return all(_DISK_LOOKS[name].fullmatch(w) or w.isdigit() for w in told or [""])


__all__ = ["uses_a_disk"]
