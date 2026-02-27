"""
Patch application using git apply.
Applies unified diffs to a working copy of the codebase.
"""

import re
import subprocess
import shutil
import tempfile
from pathlib import Path
from dataclasses import dataclass

from rich.console import Console

console = Console()


@dataclass
class PatchResult:
    """Result of applying a patch."""
    success: bool
    message: str
    patch_file: str = ""


def _collapse_blank_runs(lines: list[str]) -> list[str]:
    """Collapse consecutive blank lines into a single blank line."""
    collapsed: list[str] = []
    prev_blank = False
    for line in lines:
        is_blank = line == ""
        if is_blank and prev_blank:
            continue
        collapsed.append(line)
        prev_blank = is_blank
    return collapsed


def _resolve_patch_path(working_dir: Path, patch_path: str) -> Path:
    """
    Resolve patch paths robustly.
    Handles model mistakes like missing `src/` prefix or leading `./`.
    """
    raw = patch_path.strip().strip('"').strip("'").replace("\\", "/")
    candidates: list[str] = []
    if raw:
        candidates.append(raw)
        if raw.startswith("./"):
            candidates.append(raw[2:])
        if not raw.startswith("src/"):
            candidates.append(f"src/{raw.lstrip('./')}")

    seen: set[str] = set()
    for rel in candidates:
        rel = rel.strip().lstrip("/")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        candidate = working_dir / rel
        if candidate.exists():
            return candidate

    fallback = candidates[0] if candidates else raw
    return working_dir / fallback.strip().lstrip("/")


def _has_meaningful_context(lines: list[str]) -> bool:
    return any(line.strip() for line in lines)


def _fix_hunk_headers(diff_text: str) -> str:
    """
    Recalculates unified diff hunk headers (@@ -start,len +start,len @@)
    to match the actual line counts in each hunk. LLMs often miscount.
    """
    lines = diff_text.splitlines()
    fixed_lines = []
    
    hunk_header_re = re.compile(r'^@@ -(\d+),?\d* \+(\d+),?\d* @@(.*)')
    
    current_header_idx = -1
    orig_count = 0
    new_count = 0
    
    for i in range(len(lines)):
        line = lines[i]
        match = hunk_header_re.match(line)
        
        if match:
            if current_header_idx != -1:
                h_match = hunk_header_re.match(fixed_lines[current_header_idx])
                s_orig, s_new, tail = h_match.groups()
                fixed_lines[current_header_idx] = f"@@ -{s_orig},{orig_count} +{s_new},{new_count} @@{tail}"
            
            current_header_idx = len(fixed_lines)
            orig_count = 0
            new_count = 0
            fixed_lines.append(line)
        elif current_header_idx != -1:
            if (line.startswith('---') and not line.startswith('--- ')) or (line.startswith('+++') and i+1 < len(lines) and lines[i+1].startswith('@@')):
                # Note: --- is used for separators sometimes, but --- path is for headers.
                pass 
            
            if line.startswith('--- ') or (line.startswith('+++ ') and i+1 < len(lines) and lines[i+1].startswith('@@')):
                 h_match = hunk_header_re.match(fixed_lines[current_header_idx])
                 s_orig, s_new, tail = h_match.groups()
                 fixed_lines[current_header_idx] = f"@@ -{s_orig},{orig_count} +{s_new},{new_count} @@{tail}"
                 current_header_idx = -1
                 fixed_lines.append(line)
            else:
                if line.startswith('-'):
                    orig_count += 1
                elif line.startswith('+'):
                    new_count += 1
                else:
                    orig_count += 1
                    new_count += 1
                fixed_lines.append(line)
        else:
            fixed_lines.append(line)
            
    if current_header_idx != -1:
        h_match = hunk_header_re.match(fixed_lines[current_header_idx])
        s_orig, s_new, tail = h_match.groups()
        fixed_lines[current_header_idx] = f"@@ -{s_orig},{orig_count} +{s_new},{new_count} @@{tail}"
        
    return '\n'.join(fixed_lines)


def apply_patch(
    diff_text: str,
    working_dir: Path,
    dry_run: bool = False,
) -> PatchResult:
    """
    Apply a unified diff to a working directory using git apply.

    Args:
        diff_text: The unified diff text.
        working_dir: Directory to apply the patch in.
        dry_run: If True, only check if the patch applies cleanly.

    Returns:
        PatchResult with success status and message.
    """
    if not diff_text.strip():
        return PatchResult(success=False, message="Empty patch")

    # Fix empty context lines and normalize spacing
    fixed_lines = []
    in_hunk = False
    for line in diff_text.split('\n'):
        if line.startswith("@@"):
            in_hunk = True
        elif line.startswith("--- ") or line.startswith("+++ "):
            in_hunk = False
            
        if in_hunk:
            if line == "":
                fixed_lines.append(" ")
            elif not line.startswith(("+", "-", " ", "@@")):
                # Likely a context line where LLM forgot the leading space
                fixed_lines.append(" " + line)
            else:
                fixed_lines.append(line)
        else:
            fixed_lines.append(line)
    
    diff_text = '\n'.join(fixed_lines)
    
    # Recalculate headers
    diff_text = _fix_hunk_headers(diff_text)
    
    if not diff_text.endswith('\n'):
        diff_text += '\n'

    # Write diff to temp file
    try:
        patch_file = working_dir / ".tmp_patch.diff"
        patch_file.write_text(diff_text, encoding="utf-8")
    except OSError as e:
        return PatchResult(success=False, message=f"Failed to write patch file: {e}")

    try:
        cmd = ["git", "apply", "-C1", "--recount", "--whitespace=nowarn"]
        if dry_run:
            cmd.append("--check")
        cmd.append(str(patch_file))

        result = subprocess.run(
            cmd,
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            timeout=30,
        )

        if result.returncode == 0:
            action = "would apply" if dry_run else "applied"
            return PatchResult(
                success=True,
                message=f"Patch {action} successfully",
                patch_file=str(patch_file),
            )
        else:
            # git apply failed, try fuzzy fallback
            console.print(f"[yellow]git apply failed, trying fuzzy fallback...[/yellow]")
            fuzzy_result = _fuzzy_apply(diff_text, working_dir, dry_run)
            fuzzy_result.patch_file = str(patch_file)
            return fuzzy_result

    except FileNotFoundError:
        # git not available, try manual apply
        return _manual_apply(diff_text, working_dir, dry_run)
    except subprocess.TimeoutExpired:
        return PatchResult(success=False, message="Patch application timed out")
    except Exception as e:
        return PatchResult(success=False, message=f"Unexpected error: {e}")
    finally:
        # Clean up temp file
        try:
            if "patch_file" in locals():
                pass # patch_file.unlink(missing_ok=True)
        except OSError:
            pass

def _fuzzy_apply(
    diff_text: str,
    working_dir: Path,
    dry_run: bool = False,
) -> PatchResult:
    """
    Fallback manual patch application that uses fuzzy context matching.
    """
    current_file = None
    # hunk: (old_start, context_removes, context_adds)
    hunks: dict[str, list[tuple[int, list[str], list[str]]]] = {}

    lines = diff_text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            if current_file not in hunks:
                hunks[current_file] = []
            i += 1
            continue
        if line.startswith("--- a/"):
            i += 1
            continue
        if line.startswith("@@"):
            match = re.search(r"@@ -(\d+)", line)
            if match and current_file:
                old_start = int(match.group(1))
                removes: list[str] = []
                adds: list[str] = []
                i += 1
                while i < len(lines):
                    hline = lines[i]
                    if hline.startswith("@@") or hline.startswith("diff ") or hline.startswith("--- ") or hline.startswith("+++ "):
                        break
                    if hline.startswith("-"):
                        removes.append(hline[1:])
                    elif hline.startswith("+"):
                        adds.append(hline[1:])
                    elif hline.startswith(" "):
                        removes.append(hline[1:])
                        adds.append(hline[1:])
                    i += 1
                hunks[current_file].append((old_start, removes, adds))
                continue
        i += 1

    if not hunks:
        return PatchResult(success=False, message="No valid hunks found for fuzzy apply")

    errors = []
    applied_files = []
    
    for file_path, file_hunks in hunks.items():
        full_path = _resolve_patch_path(working_dir, file_path)
        if not full_path.exists():
            # Allow creating new files when diff hunks are additive-only.
            can_create = all(not _has_meaningful_context(removes) for _, removes, _ in file_hunks)
            if can_create:
                full_path.parent.mkdir(parents=True, exist_ok=True)
                full_path.write_text("", encoding="utf-8")
            else:
                errors.append(f"File not found: {file_path}")
                continue
            
        try:
            content = full_path.read_text(encoding="utf-8")
            new_file_lines = content.splitlines()
            
            # Apply hunks in reverse to preserve line offsets
            # Sort by old_start descending
            sorted_hunks = sorted(file_hunks, key=lambda x: x[0], reverse=True)
            
            for old_start, removes, adds in sorted_hunks:
                # Trailing empty context lines are frequently unstable in LLM diffs.
                # Trim them for matching/replacement robustness.
                match_removes = list(removes)
                match_adds = list(adds)
                while match_removes and match_removes[-1] == "":
                    match_removes.pop()
                while match_adds and match_adds[-1] == "":
                    match_adds.pop()
                match_removes = _collapse_blank_runs(match_removes)
                match_adds = _collapse_blank_runs(match_adds)

                # 1. Try exact match at suggested line
                start_idx = max(0, old_start - 1)
                match_found = False

                # Reject pathological hunks whose anchor line is wildly out of range.
                if match_removes and old_start > len(new_file_lines) + 200:
                    errors.append(
                        f"Hunk line out of range in {file_path}: {old_start} (file has {len(new_file_lines)} lines)"
                    )
                    continue
                
                # Search window around suggested line
                for offset in [0, -1, 1, -2, 2, -3, 3, -5, 5, -10, 10, -20, 20]:
                    check_idx = start_idx + offset
                    if check_idx < 0 or check_idx + len(match_removes) > len(new_file_lines):
                        continue
                    
                    if new_file_lines[check_idx : check_idx + len(match_removes)] == match_removes:
                        # Found exact match
                        new_file_lines[check_idx : check_idx + len(match_removes)] = match_adds
                        match_found = True
                        break
                
                if not match_found:
                    # 2. Try fuzzy match (ignore whitespace)
                    removes_stripped = [l.strip() for l in match_removes]
                    for check_idx in range(len(new_file_lines) - len(match_removes) + 1):
                        window_stripped = [l.strip() for l in new_file_lines[check_idx : check_idx + len(match_removes)]]
                        if window_stripped == removes_stripped:
                            new_file_lines[check_idx : check_idx + len(match_removes)] = match_adds
                            match_found = True
                            break

                if not match_found and not match_removes:
                    # Pure-add hunk for new/empty context: insert near suggested position.
                    insert_idx = min(max(0, start_idx), len(new_file_lines))
                    new_file_lines[insert_idx:insert_idx] = match_adds
                    match_found = True
                            
                if not match_found:
                    errors.append(f"Could not find context for hunk in {file_path} near line {old_start}")

            if not dry_run and not errors:
                full_path.write_text("\n".join(new_file_lines) + ("\n" if content.endswith("\n") else ""), encoding="utf-8")
                applied_files.append(str(full_path.relative_to(working_dir)))
                
        except Exception as e:
            errors.append(f"Failed to process {file_path}: {e}")

    if errors:
        shown = errors[:8]
        remaining = len(errors) - len(shown)
        tail = f"; ... ({remaining} more)" if remaining > 0 else ""
        return PatchResult(success=False, message=f"Fuzzy apply failed: {'; '.join(shown)}{tail}")
        
    return PatchResult(success=True, message=f"Fuzzy applied to {', '.join(applied_files)}")


def _manual_apply(
    diff_text: str,
    working_dir: Path,
    dry_run: bool = False,
) -> PatchResult:
    """
    Fallback manual patch application for environments without git.
    Handles simple unified diffs only.
    """
    import re

    current_file = None
    hunks: dict[str, list[tuple[int, list[str], list[str]]]] = {}

    lines = diff_text.split("\n")
    i = 0

    while i < len(lines):
        line = lines[i]

        # New file
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            if current_file not in hunks:
                hunks[current_file] = []
            i += 1
            continue

        # Skip --- lines
        if line.startswith("--- a/"):
            i += 1
            continue

        # Hunk header
        if line.startswith("@@"):
            match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if match and current_file:
                old_start = int(match.group(1))
                removes: list[str] = []
                adds: list[str] = []
                i += 1

                while i < len(lines):
                    hline = lines[i]
                    if hline.startswith("@@") or hline.startswith("diff ") or hline.startswith("--- ") or hline.startswith("+++ "):
                        break
                    if hline.startswith("-"):
                        removes.append(hline[1:])
                    elif hline.startswith("+"):
                        adds.append(hline[1:])
                    elif hline.startswith(" "):
                        removes.append(hline[1:])
                        adds.append(hline[1:])
                    i += 1

                hunks[current_file].append((old_start, removes, adds))
                continue

        i += 1

    if not hunks:
        return PatchResult(success=False, message="No valid hunks found in patch")

    if dry_run:
        return PatchResult(success=True, message="Dry run: patch appears valid")

    # Apply hunks
    try:
        for file_path, file_hunks in hunks.items():
            full_path = working_dir / file_path

            if full_path.exists():
                content = full_path.read_text(encoding="utf-8")
                file_lines = content.split("\n")
            else:
                # New file
                full_path.parent.mkdir(parents=True, exist_ok=True)
                file_lines = []

            # Apply hunks in reverse order to preserve line numbers
            for old_start, removes, adds in reversed(file_hunks):
                idx = old_start - 1  # 0-indexed
                # Remove old lines
                del file_lines[idx:idx + len(removes)]
                # Insert new lines
                for j, add_line in enumerate(adds):
                    file_lines.insert(idx + j, add_line)

            full_path.write_text("\n".join(file_lines), encoding="utf-8")

        return PatchResult(success=True, message="Patch applied manually")
    except Exception as e:
        return PatchResult(success=False, message=f"Manual apply failed: {e}")


def create_working_copy(source_dir: Path, target_dir: Path) -> Path:
    """
    Create a working copy of the source directory.

    Args:
        source_dir: Source directory to copy.
        target_dir: Target parent directory.

    Returns:
        Path to the working copy.
    """
    work_dir = target_dir / "work"
    if work_dir.exists():
        shutil.rmtree(work_dir)

    shutil.copytree(
        source_dir, work_dir, dirs_exist_ok=False,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"),
    )
    console.print(f"[blue]Created working copy at {work_dir}[/blue]")
    return work_dir
