export function normalizeSlashes(path: string): string {
  return path.replace(/\\/g, "/");
}

export function dirname(path: string): string {
  const normalized = normalizeSlashes(path);
  const index = normalized.lastIndexOf("/");
  return index < 0 ? "" : path.slice(0, index);
}

export function basename(path: string): string {
  const normalized = normalizeSlashes(path);
  return normalized.slice(normalized.lastIndexOf("/") + 1);
}

export function stem(path: string): string {
  const file = basename(path);
  const dot = file.lastIndexOf(".");
  return dot > 0 ? file.slice(0, dot) : file;
}

export function joinPath(dir: string, name: string): string {
  if (!dir) return name;
  const separator = dir.includes("\\") ? "\\" : "/";
  return `${dir.replace(/[\\/]$/, "")}${separator}${name}`;
}

export function isAbsolutePath(path: string): boolean {
  return (
    /^[a-zA-Z]:[\\/]/.test(path) ||
    path.startsWith("\\\\") ||
    path.startsWith("/")
  );
}

export function defaultExoPath(sourcePath: string): string {
  return sourcePath
    ? joinPath(dirname(sourcePath), `${stem(sourcePath)}-auto-edit.exo`)
    : "";
}

export function defaultCheckpointPath(sourcePath: string): string {
  return sourcePath
    ? joinPath(dirname(sourcePath), `${stem(sourcePath)}-editorial.json`)
    : "";
}

export function ensureExoExtension(path: string): string {
  return /\.exo$/i.test(path) ? path : `${path}.exo`;
}

export function validExoPath(path: string): boolean {
  return path === path.trim() && isAbsolutePath(path) && /\.exo$/i.test(path);
}
