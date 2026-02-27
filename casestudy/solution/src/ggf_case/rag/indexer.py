"""
Codebase indexer for RAG.
Builds a manifest of source files with content chunks.

BASELINE: Fixed-window chunking is provided and working.
TODO: Implement AST-aware chunking for Phase 1.
"""

import hashlib
import json
import re
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Optional

from rich.console import Console

console = Console()


@dataclass
class CodeChunk:
    """A chunk of source code with metadata."""
    file_path: str
    start_line: int
    end_line: int
    content: str
    content_hash: str
    language: str = "typescript"
    symbols: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    chunk_type: str = "fixed"  # "fixed", "ast", "hybrid"


@dataclass
class CodebaseIndex:
    """Index of all code chunks in the codebase."""
    chunks: list[CodeChunk] = field(default_factory=list)
    file_hashes: dict[str, str] = field(default_factory=dict)
    version: str = "1.0.0"


def hash_content(content: str) -> str:
    """SHA-256 hash of content."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


def extract_symbols(content: str) -> list[str]:
    """Extract function/class/interface names from TypeScript code."""
    symbols: list[str] = []
    for line in content.split("\n"):
        stripped = line.strip()
        for keyword in ("export function ", "export const ", "function ", "interface ", "type ", "class "):
            if stripped.startswith(keyword):
                rest = stripped[len(keyword):].split("(")[0].split("{")[0].split("<")[0].split(":")[0].strip()
                if rest:
                    symbols.append(rest)
    return symbols


def extract_imports(content: str) -> list[str]:
    """Extract import paths from TypeScript/JavaScript code."""
    imports: list[str] = []
    for line in content.split("\n"):
        stripped = line.strip()
        # Match: import { ... } from "path"  or  import ... from "path"
        match = re.search(r'from\s+["\']([^"\']+)["\']', stripped)
        if match:
            imports.append(match.group(1))
        # Match: import "path"
        elif stripped.startswith("import ") and ("'" in stripped or '"' in stripped):
            match = re.search(r'import\s+["\']([^"\']+)["\']', stripped)
            if match:
                imports.append(match.group(1))
    return imports


def _find_ast_boundaries(lines: list[str]) -> list[tuple[int, int, str]]:
    """Find function/class/interface boundaries in TypeScript code.
    Returns list of (start_line_0indexed, end_line_0indexed, symbol_name).

    Uses regex to detect top-level declarations, then brace-depth matching
    to find the closing brace. Handles nested braces correctly.
    String literals and template literals are skipped to avoid false brace counts.
    """
    # Patterns ordered by specificity — first match wins
    DECL_PATTERNS: list[re.Pattern] = [
        # export (async) function name
        re.compile(r'^(?:export\s+(?:default\s+)?)?(?:async\s+)?function[*]?\s+(\w+)'),
        # export abstract class / class
        re.compile(r'^(?:export\s+)?(?:abstract\s+)?class\s+(\w+)'),
        # export interface
        re.compile(r'^(?:export\s+)?interface\s+(\w+)'),
        # export type alias with block: export type X = { ...
        re.compile(r'^(?:export\s+)?type\s+(\w+)\s*=\s*\{'),
        # export const/let/var x = (async)? function | arrow fn
        re.compile(r'^(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?(?:function|\()'),
    ]

    boundaries: list[tuple[int, int, str]] = []
    n = len(lines)
    i = 0

    while i < n:
        stripped = lines[i].lstrip()

        # Skip blank lines, comment-only lines, and import/export-from lines
        if (
            not stripped
            or stripped.startswith('//')
            or stripped.startswith('*')
            or stripped.startswith('/*')
            or re.match(r'^import\s', stripped)
            or re.match(r'^export\s+\{', stripped)
            or re.match(r'^export\s+\*', stripped)
        ):
            i += 1
            continue

        symbol: str = ""
        for pattern in DECL_PATTERNS:
            m = pattern.match(stripped)
            if m:
                symbol = m.group(1)
                break

        if not symbol:
            i += 1
            continue

        # Found a declaration — walk forward counting braces to find the end
        start = i
        depth = 0
        found_open = False
        in_str_single = False
        in_str_double = False
        in_template = 0  # counter for nested template literals
        in_line_comment = False
        prev_ch = ''

        j = i
        closed = False
        while j < n:
            in_line_comment = False
            line = lines[j]
            k = 0
            while k < len(line):
                ch = line[k]
                # Line comment — skip rest of line
                if not in_str_single and not in_str_double and in_template == 0:
                    if ch == '/' and k + 1 < len(line) and line[k + 1] == '/':
                        break  # skip to next line
                # Toggle string state
                if ch == "'" and not in_str_double and in_template == 0 and prev_ch != '\\':
                    in_str_single = not in_str_single
                elif ch == '"' and not in_str_single and in_template == 0 and prev_ch != '\\':
                    in_str_double = not in_str_double
                elif ch == '`' and not in_str_single and not in_str_double and prev_ch != '\\':
                    if in_template > 0:
                        in_template -= 1
                    else:
                        in_template += 1
                elif not in_str_single and not in_str_double:
                    if ch == '{':
                        depth += 1
                        found_open = True
                    elif ch == '}':
                        depth -= 1
                        if found_open and depth == 0:
                            boundaries.append((start, j, symbol))
                            i = j + 1
                            closed = True
                            break
                prev_ch = ch
                k += 1
            if closed:
                break
            j += 1

        if not closed:
            # No matching brace found — treat declaration line as a single-line chunk
            boundaries.append((start, start, symbol))
            i = start + 1

    return boundaries


def chunk_file(
    file_path: Path,
    base_dir: Path,
    chunk_size: int = 60,
    strategy: str = "fixed",
) -> list[CodeChunk]:
    """
    Split a file into chunks using the specified strategy.

    Args:
        file_path: Path to the source file.
        base_dir: Base directory for relative path computation.
        chunk_size: Lines per chunk (for fixed strategy).
        strategy: "fixed" (window-based), "ast" (function boundaries), "hybrid" (both).

    Returns:
        List of CodeChunk objects.
    """
    try:
        content = file_path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []

    lines = content.split("\n")
    rel_path = str(file_path.relative_to(base_dir)).replace("\\", "/")
    lang = "typescript" if file_path.suffix in (".ts", ".tsx") else "javascript"
    file_imports = extract_imports(content)

    if strategy == "ast":
        return _chunk_ast(lines, rel_path, lang, file_imports)
    elif strategy == "hybrid":
        fixed = _chunk_fixed(lines, rel_path, lang, file_imports, chunk_size)
        ast = _chunk_ast(lines, rel_path, lang, file_imports)
        return fixed + ast
    else:
        return _chunk_fixed(lines, rel_path, lang, file_imports, chunk_size)


# ============================================================================
# BASELINE: Fixed-window chunking (PROVIDED — do not modify)
# ============================================================================

def _chunk_fixed(
    lines: list[str],
    rel_path: str,
    lang: str,
    file_imports: list[str],
    chunk_size: int = 60,
) -> list[CodeChunk]:
    """Fixed-window chunking with overlap."""
    content = "\n".join(lines)
    chunks: list[CodeChunk] = []

    if len(lines) <= chunk_size:
        chunks.append(CodeChunk(
            file_path=rel_path,
            start_line=1,
            end_line=len(lines),
            content=content,
            content_hash=hash_content(content),
            language=lang,
            symbols=extract_symbols(content),
            imports=file_imports,
            chunk_type="fixed",
        ))
        return chunks

    overlap = 10
    start = 0
    while start < len(lines):
        end = min(start + chunk_size, len(lines))
        chunk_content = "\n".join(lines[start:end])
        chunks.append(CodeChunk(
            file_path=rel_path,
            start_line=start + 1,
            end_line=end,
            content=chunk_content,
            content_hash=hash_content(chunk_content),
            language=lang,
            symbols=extract_symbols(chunk_content),
            imports=file_imports,
            chunk_type="fixed",
        ))
        start = end - overlap
        if start + overlap >= len(lines):
            break

    return chunks


# ============================================================================
# TODO: Implement AST-aware chunking
# ============================================================================

def _chunk_ast(
    lines: list[str],
    rel_path: str,
    lang: str,
    file_imports: list[str],
) -> list[CodeChunk]:
    """AST-aware chunking at function/class/interface boundaries.

    Each top-level declaration (function, class, interface) becomes its
    own chunk, preserving semantic cohesion for retrieval. A header chunk
    is prepended for file-level imports and ambient declarations. Falls
    back to fixed-window chunking if no AST boundaries are detected.
    """
    boundaries = _find_ast_boundaries(lines)

    if not boundaries:
        # No parseable boundaries — degrade gracefully to fixed chunking
        return _chunk_fixed(lines, rel_path, lang, file_imports)

    chunks: list[CodeChunk] = []

    # --- Header chunk: everything before the first declaration ---
    first_start = boundaries[0][0]
    if first_start > 0:
        header_content = "\n".join(lines[:first_start])
        if header_content.strip():
            chunks.append(CodeChunk(
                file_path=rel_path,
                start_line=1,
                end_line=first_start,
                content=header_content,
                content_hash=hash_content(header_content),
                language=lang,
                symbols=extract_symbols(header_content),
                imports=file_imports,
                chunk_type="ast",
            ))

    # --- One chunk per declaration block ---
    for start, end, symbol in boundaries:
        chunk_content = "\n".join(lines[start : end + 1])
        if not chunk_content.strip():
            continue
        chunks.append(CodeChunk(
            file_path=rel_path,
            start_line=start + 1,   # convert to 1-indexed
            end_line=end + 1,
            content=chunk_content,
            content_hash=hash_content(chunk_content),
            language=lang,
            symbols=[symbol] if symbol else extract_symbols(chunk_content),
            imports=file_imports,
            chunk_type="ast",
        ))

    # If for some reason we ended up with nothing, fall back
    return chunks if chunks else _chunk_fixed(lines, rel_path, lang, file_imports)


# ============================================================================
# Index management (PROVIDED — do not modify)
# ============================================================================

def index_codebase(
    source_dir: Path,
    extensions: Optional[list[str]] = None,
    chunk_size: int = 60,
    strategy: str = "fixed",
) -> CodebaseIndex:
    """
    Index all source files in a directory.

    Args:
        source_dir: Root directory to index.
        extensions: File extensions to include (default: .ts, .tsx, .js, .mjs).
        chunk_size: Lines per chunk (for fixed strategy).
        strategy: Chunking strategy: "fixed", "ast", or "hybrid".

    Returns:
        CodebaseIndex with all chunks.
    """
    if extensions is None:
        extensions = [".ts", ".tsx", ".js", ".mjs"]

    index = CodebaseIndex()

    if not source_dir.exists():
        console.print(f"[red]Source directory not found: {source_dir}[/red]")
        return index

    source_files = []
    for ext in extensions:
        source_files.extend(source_dir.rglob(f"*{ext}"))

    # Filter out node_modules and dist
    source_files = [
        f for f in source_files
        if "node_modules" not in str(f) and "dist" not in str(f)
    ]

    console.print(f"[blue]Indexing {len(source_files)} files ({strategy} strategy) from {source_dir}[/blue]")

    for file_path in sorted(source_files):
        try:
            content = file_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        rel_path = str(file_path.relative_to(source_dir)).replace("\\", "/")
        index.file_hashes[rel_path] = hash_content(content)

        chunks = chunk_file(file_path, source_dir, chunk_size, strategy)
        index.chunks.extend(chunks)

    console.print(f"[green]Indexed {len(index.chunks)} chunks from {len(index.file_hashes)} files[/green]")
    return index


def save_index(index: CodebaseIndex, output_path: Path) -> None:
    """Save index to JSON file."""
    data = {
        "version": index.version,
        "file_hashes": index.file_hashes,
        "chunks": [asdict(c) for c in index.chunks],
    }
    output_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    console.print(f"[green]Index saved to {output_path}[/green]")


def load_index(index_path: Path) -> CodebaseIndex:
    """Load index from JSON file."""
    data = json.loads(index_path.read_text(encoding="utf-8"))
    index = CodebaseIndex(
        version=data.get("version", "1.0.0"),
        file_hashes=data.get("file_hashes", {}),
        chunks=[
            CodeChunk(**chunk) for chunk in data.get("chunks", [])
        ],
    )
    return index
