"""ACP diff-block compaction keeps edits past 6,000 characters intact."""

from __future__ import annotations

from dodaios.agent_runtimes import acp


def test_small_acp_diff_stays_verbatim_and_normalizes_windows_path() -> None:
    blocks = acp._acp_diff_blocks(
        {
            "type": "diff",
            "path": "/C:/Repo/src/app.ts",
            "oldText": "const a = 1;\n",
            "newText": "const a = 2;\n",
        }
    )

    assert blocks == [
        {
            "path": "C:/Repo/src/app.ts",
            "oldText": "const a = 1;\n",
            "newText": "const a = 2;\n",
        }
    ]


def test_large_acp_diff_emits_unified_patch_with_exact_counts() -> None:
    # A 6,500+ char file edited at line 1 and at the very end would previously
    # have its tail sliced off at 6,000 characters.
    body = [f"const filler_{i:03d} = '{'x' * 50}';" for i in range(110)]
    old_lines = ["import { oldName } from './mod';", *body, "});"]
    added_tail = [f"  expect(case_{i}).toBe({i});" for i in range(20)]
    new_lines = ["import { newName } from './mod';", *body, *added_tail, "});"]

    blocks = acp._acp_diff_blocks(
        {
            "type": "diff",
            "path": "/C:/wt/feat/src/chatFileDiff.test.ts",
            "oldText": "\n".join(old_lines) + "\n",
            "newText": "\n".join(new_lines) + "\n",
        }
    )

    assert len(blocks) == 1
    entry = blocks[0]
    assert entry["path"] == "C:/wt/feat/src/chatFileDiff.test.ts"
    assert "oldText" not in entry and "newText" not in entry
    assert entry["added"] == 21
    assert entry["removed"] == 1
    assert "+  expect(case_19).toBe(19);" in entry["patch"]
    assert "-import { oldName } from './mod';" in entry["patch"]
    assert "+import { newName } from './mod';" in entry["patch"]


def test_large_new_file_preserves_exact_added_count_when_patch_is_capped() -> None:
    lines = [f"export const line_{i:04d} = '{'v' * 40}';" for i in range(450)]
    blocks = acp._acp_diff_blocks(
        {
            "type": "diff",
            "path": "src/big.ts",
            "oldText": "",
            "newText": "\n".join(lines) + "\n",
        }
    )

    assert len(blocks) == 1
    entry = blocks[0]
    assert entry["created"] is True
    assert entry["added"] == 450
    assert entry["removed"] == 0
    assert entry["truncated"] > 0
    assert len(entry["patch"]) <= acp._ACP_DIFF_PATCH_CAP


def test_identical_or_oversized_large_acp_diffs_are_omitted() -> None:
    big = "a" * 7_000
    same = {"type": "diff", "path": "same.ts", "oldText": big, "newText": big}
    assert acp._acp_diff_blocks(same) == []
    giant = "b" * (acp._ACP_DIFF_MAX_SOURCE_CHARS + 10)
    oversized = {"type": "diff", "path": "giant.ts", "oldText": "", "newText": giant}
    assert acp._acp_diff_blocks(oversized) == []
