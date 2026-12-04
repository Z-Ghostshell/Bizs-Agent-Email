export const MAX_OUTBOUND_ATTACHMENT_BYTES = 20 * 1024 * 1024;

export type OutboundAttachmentPayload = {
  filename: string;
  content_type: string;
  content_base64: string;
};

export function formatAttachmentSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function totalAttachmentBytes(files: File[]): number {
  return files.reduce((sum, file) => sum + file.size, 0);
}

export function mergeAttachmentFiles(
  existing: File[],
  added: FileList | File[],
): File[] {
  const next = [...existing];
  for (const file of Array.from(added)) {
    next.push(file);
  }
  return next;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = reader.result;
      if (typeof result !== "string") {
        reject(new Error(`Failed to read ${file.name}`));
        return;
      }
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(new Error(`Failed to read ${file.name}`));
    reader.readAsDataURL(file);
  });
}

export async function filesToOutboundAttachments(
  files: File[],
): Promise<OutboundAttachmentPayload[]> {
  const payloads: OutboundAttachmentPayload[] = [];
  for (const file of files) {
    payloads.push({
      filename: file.name,
      content_type: file.type || "application/octet-stream",
      content_base64: await readFileAsBase64(file),
    });
  }
  return payloads;
}
