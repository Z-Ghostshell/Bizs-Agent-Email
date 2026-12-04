export type DocumentPreviewKind = "pdf" | "text" | "image" | "unsupported";

export const UNSUPPORTED_PREVIEW_MESSAGE = "不支持预览此文件类型";

export const TEXT_TOO_LARGE_PREVIEW_MESSAGE = "文件过大，无法预览，请使用下载";

/** File extensions that open in the text/code preview (lowercase, with dot). */
const TEXT_PREVIEW_EXTENSIONS = new Set([
  ".txt",
  ".text",
  ".md",
  ".markdown",
  ".mdown",
  ".mkd",
  ".rst",
  ".adoc",
  ".asciidoc",
  ".log",
  ".json",
  ".jsonc",
  ".jsonl",
  ".ndjson",
  ".yaml",
  ".yml",
  ".toml",
  ".xml",
  ".xsl",
  ".xslt",
  ".csv",
  ".tsv",
  ".ini",
  ".cfg",
  ".conf",
  ".config",
  ".properties",
  ".env",
  ".sql",
  ".graphql",
  ".gql",
  ".proto",
  ".html",
  ".htm",
  ".xhtml",
  ".css",
  ".scss",
  ".sass",
  ".less",
  ".js",
  ".mjs",
  ".cjs",
  ".jsx",
  ".ts",
  ".mts",
  ".cts",
  ".tsx",
  ".vue",
  ".svelte",
  ".sh",
  ".bash",
  ".zsh",
  ".fish",
  ".ps1",
  ".psm1",
  ".bat",
  ".cmd",
  ".py",
  ".pyw",
  ".pyi",
  ".rb",
  ".go",
  ".rs",
  ".java",
  ".kt",
  ".kts",
  ".scala",
  ".sc",
  ".cs",
  ".cpp",
  ".cc",
  ".cxx",
  ".c",
  ".h",
  ".hpp",
  ".hh",
  ".m",
  ".mm",
  ".swift",
  ".php",
  ".pl",
  ".pm",
  ".lua",
  ".r",
  ".ex",
  ".exs",
  ".erl",
  ".hrl",
  ".clj",
  ".cljs",
  ".hs",
  ".elm",
  ".dart",
  ".vb",
  ".fs",
  ".fsx",
  ".zig",
  ".v",
  ".sol",
  ".diff",
  ".patch",
  ".editorconfig",
  ".gitattributes",
  ".gitignore",
  ".dockerignore",
  ".prettierrc",
  ".eslintrc",
  ".nvmrc",
  ".npmrc",
]);

const IMAGE_PREVIEW_EXTENSIONS = new Set([
  ".png",
  ".jpg",
  ".jpeg",
  ".gif",
  ".webp",
  ".bmp",
  ".ico",
  ".avif",
  ".svg",
  ".tif",
  ".tiff",
  ".heic",
  ".heif",
]);

const PDF_EXTENSIONS = new Set([".pdf"]);

const TEXT_PREVIEW_CONTENT_TYPES = new Set([
  "application/json",
  "application/ld+json",
  "application/xml",
  "application/xhtml+xml",
  "application/javascript",
  "application/ecmascript",
  "application/x-javascript",
  "application/x-yaml",
  "application/yaml",
  "application/toml",
  "application/sql",
  "application/graphql",
  "application/x-sh",
  "application/x-bash",
  "application/x-python",
  "application/x-ruby",
  "application/rtf",
]);

/** Max bytes to load into an in-app text preview (larger files: unsupported in modal). */
export const MAX_TEXT_PREVIEW_BYTES = 2 * 1024 * 1024;

function extensionOf(filename: string): string {
  const dot = filename.lastIndexOf(".");
  if (dot < 0) return "";
  return filename.slice(dot).toLowerCase();
}

function normalizeContentType(contentType: string): string {
  return (contentType || "").split(";")[0].trim().toLowerCase();
}

function isTextPreviewContentType(contentType: string): boolean {
  const ct = normalizeContentType(contentType);
  if (!ct) return false;
  if (TEXT_PREVIEW_CONTENT_TYPES.has(ct)) return true;
  if (ct.startsWith("text/")) return true;
  if (ct.endsWith("+json") || ct.endsWith("+xml")) return true;
  return false;
}

function isImagePreviewContentType(contentType: string): boolean {
  const ct = normalizeContentType(contentType);
  return ct.startsWith("image/");
}

function basePreviewKind(
  filename: string,
  contentType: string,
): Exclude<DocumentPreviewKind, "unsupported"> | null {
  const ext = extensionOf(filename);
  const ct = normalizeContentType(contentType);

  if (PDF_EXTENSIONS.has(ext) || ct === "application/pdf") return "pdf";
  if (
    IMAGE_PREVIEW_EXTENSIONS.has(ext) ||
    isImagePreviewContentType(contentType)
  ) {
    return "image";
  }
  if (
    TEXT_PREVIEW_EXTENSIONS.has(ext) ||
    isTextPreviewContentType(contentType)
  ) {
    return "text";
  }
  if (
    ct === "application/octet-stream" &&
    (TEXT_PREVIEW_EXTENSIONS.has(ext) ||
      PDF_EXTENSIONS.has(ext) ||
      IMAGE_PREVIEW_EXTENSIONS.has(ext))
  ) {
    if (PDF_EXTENSIONS.has(ext)) return "pdf";
    if (IMAGE_PREVIEW_EXTENSIONS.has(ext)) return "image";
    return "text";
  }
  return null;
}

/** Resolve how an attachment should render in the preview modal (always opens). */
export function resolveDocumentPreviewKind(
  filename: string,
  contentType: string,
  sizeBytes?: number,
): DocumentPreviewKind {
  const kind = basePreviewKind(filename, contentType);
  if (!kind) return "unsupported";
  if (
    kind === "text" &&
    sizeBytes !== undefined &&
    sizeBytes > MAX_TEXT_PREVIEW_BYTES
  ) {
    return "unsupported";
  }
  return kind;
}

export function unsupportedPreviewMessage(
  filename: string,
  contentType: string,
  sizeBytes?: number,
): string {
  const kind = basePreviewKind(filename, contentType);
  if (
    kind === "text" &&
    sizeBytes !== undefined &&
    sizeBytes > MAX_TEXT_PREVIEW_BYTES
  ) {
    return TEXT_TOO_LARGE_PREVIEW_MESSAGE;
  }
  return UNSUPPORTED_PREVIEW_MESSAGE;
}
