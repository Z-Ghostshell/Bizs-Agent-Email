import { useRef } from "react";
import { Paperclip, X } from "lucide-react";
import {
  MAX_OUTBOUND_ATTACHMENT_BYTES,
  formatAttachmentSize,
  mergeAttachmentFiles,
  totalAttachmentBytes,
} from "../utils/outboundAttachments";

interface Props {
  files: File[];
  onChange: (files: File[]) => void;
  disabled?: boolean;
  id?: string;
}

export default function AttachmentPicker({
  files,
  onChange,
  disabled = false,
  id = "attachment-input",
}: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const totalBytes = totalAttachmentBytes(files);
  const overLimit = totalBytes > MAX_OUTBOUND_ATTACHMENT_BYTES;

  function onPick(e: React.ChangeEvent<HTMLInputElement>) {
    if (!e.target.files?.length) return;
    onChange(mergeAttachmentFiles(files, e.target.files));
    e.target.value = "";
  }

  function removeAt(index: number) {
    onChange(files.filter((_, i) => i !== index));
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={disabled}
          onClick={() => inputRef.current?.click()}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-secondary/80 px-2.5 py-1.5 text-xs text-foreground hover:bg-secondary disabled:opacity-50"
        >
          <Paperclip className="h-3.5 w-3.5" />
          Add attachment
        </button>
        {files.length > 0 && (
          <span
            className={`text-xs ${overLimit ? "text-red-500" : "text-muted-foreground"}`}
          >
            {formatAttachmentSize(totalBytes)} /{" "}
            {formatAttachmentSize(MAX_OUTBOUND_ATTACHMENT_BYTES)}
          </span>
        )}
      </div>
      <input
        ref={inputRef}
        id={id}
        type="file"
        multiple
        className="hidden"
        disabled={disabled}
        onChange={onPick}
      />
      {files.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {files.map((file, index) => (
            <li
              key={`${file.name}-${file.size}-${index}`}
              className="inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-secondary/60 px-2 py-1 text-xs"
            >
              <span className="truncate">{file.name}</span>
              <span className="shrink-0 text-muted-foreground">
                ({formatAttachmentSize(file.size)})
              </span>
              <button
                type="button"
                disabled={disabled}
                onClick={() => removeAt(index)}
                className="rounded p-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50"
                aria-label={`Remove ${file.name}`}
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {overLimit && (
        <p className="text-xs text-red-500">
          Total attachment size exceeds 20 MB limit.
        </p>
      )}
    </div>
  );
}
