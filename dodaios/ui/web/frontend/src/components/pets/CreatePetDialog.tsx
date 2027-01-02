import { useEffect, useId, useRef, useState } from "react";
import { Download, FileJson, ImageUp } from "lucide-react";

import { CountedField, FieldError, PetDialogFrame } from "@/components/pets/petDialogParts";
import { Button } from "@/components/ui/button";
import { useCreatePet } from "@/hooks/usePets";
import { useT } from "@/i18n";
import { FRAME_SIZES, MAX_FRAMES_PER_STATE, PET_STATES } from "@/lib/petStates";
import { PET_TEMPLATE_URL, PetsRequestError, type Pet } from "@/lib/petsApi";
import { cn } from "@/lib/utils";

/** Mirrors the loader's limits (`dodaios/ui/pets/manifest.py`, docs/pets.md). */
const MAX_NAME = 40;
const MAX_DESCRIPTION = 140;
const MAX_SHEET_BYTES = 2 * 1024 * 1024;
const DEFAULT_FRAME_SIZE = 48;

type Field = "name" | "description" | "sheet" | "manifest";

/**
 * Which field a server refusal belongs to, read from its `detail`. The
 * backend names the part it rejected ("manifest: …", "name must be …"); a
 * detail that names none is about the picture, the part most likely wrong.
 */
export function fieldForDetail(detail: string): Field {
  const text = detail.toLowerCase();
  if (text.includes("manifest") || text.includes("pet.json")) return "manifest";
  if (text.includes("description")) return "description";
  if (/\bname\b/.test(text)) return "name";
  return "sheet";
}

function isPng(file: File): boolean {
  return file.type === "image/png" || file.name.toLowerCase().endsWith(".png");
}

function isJson(file: File): boolean {
  return file.type === "application/json" || file.name.toLowerCase().endsWith(".json");
}

/**
 * "Create pet": upload a sprite sheet in the `jarvis-pet/1` layout, name it,
 * and it joins the grid (and becomes the active pet). The checks here are the
 * cheap ones — type and size — so a wrong file is caught before an upload;
 * the backend loader stays the authority and its `detail` lands at the field
 * it is about.
 */
export function CreatePetDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (pet: Pet) => void;
}) {
  const t = useT();
  const create = useCreatePet();
  const formId = useId();
  const sheetInput = useRef<HTMLInputElement>(null);
  const manifestInput = useRef<HTMLInputElement>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [sheet, setSheet] = useState<File | null>(null);
  const [sheetUrl, setSheetUrl] = useState<string | null>(null);
  const [frameSize, setFrameSize] = useState<number>(DEFAULT_FRAME_SIZE);
  const [manifest, setManifest] = useState<File | null>(null);
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({});

  // A fresh form every time the dialog opens.
  useEffect(() => {
    if (!open) return;
    setName("");
    setDescription("");
    setSheet(null);
    setFrameSize(DEFAULT_FRAME_SIZE);
    setManifest(null);
    setErrors({});
  }, [open]);

  // The preview is a local object URL; release it when the file changes.
  useEffect(() => {
    if (!sheet) {
      setSheetUrl(null);
      return;
    }
    const url = URL.createObjectURL(sheet);
    setSheetUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [sheet]);

  function pickSheet(file: File | undefined) {
    if (!file) return;
    if (!isPng(file)) {
      setErrors((e) => ({ ...e, sheet: t("pets.create_dialog.error_not_png") }));
      return;
    }
    if (file.size > MAX_SHEET_BYTES) {
      setErrors((e) => ({ ...e, sheet: t("pets.create_dialog.error_too_big") }));
      return;
    }
    setErrors((e) => ({ ...e, sheet: undefined }));
    setSheet(file);
  }

  function pickManifest(file: File | undefined) {
    if (!file) return;
    if (!isJson(file)) {
      setErrors((e) => ({ ...e, manifest: t("pets.create_dialog.error_manifest") }));
      return;
    }
    setErrors((e) => ({ ...e, manifest: undefined }));
    setManifest(file);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    const next: Partial<Record<Field, string>> = {};
    if (!trimmed) next.name = t("pets.create_dialog.error_name");
    if (!sheet) next.sheet = t("pets.create_dialog.error_no_sheet");
    if (next.name || next.sheet) {
      setErrors(next);
      return;
    }
    setErrors({});
    try {
      const manifestText = manifest ? await manifest.text() : null;
      const pet = await create.mutateAsync({
        sheet: sheet as File,
        name: trimmed,
        description: description.trim(),
        frameSize,
        manifest: manifestText,
      });
      onCreated(pet);
      onOpenChange(false);
    } catch (error) {
      const message = (error as Error).message;
      if (error instanceof PetsRequestError && error.status === 400) {
        setErrors({ [fieldForDetail(message)]: message });
      } else {
        setErrors({ sheet: message });
      }
    }
  }

  const busy = create.isPending;
  const fieldError = (field: Field) => (
    <FieldError id={`${formId}-${field}-error`} message={errors[field]} />
  );

  return (
    <PetDialogFrame
      open={open}
      onOpenChange={onOpenChange}
      busy={busy}
      testId="create-pet-dialog"
      title={t("pets.create_dialog.title")}
      description={t("pets.create_dialog.description")}
      widthClass="max-h-[min(90dvh,760px)] w-[min(560px,calc(100vw-32px))]"
      formId={formId}
      submitTestId="create-pet-submit"
    >
      <form
        id={formId}
        noValidate
        onSubmit={(event) => void submit(event)}
        className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5 scrollbar-jarvis"
      >
        <CountedField
          id={`${formId}-name`}
          label={t("pets.create_dialog.name_label")}
          value={name}
          max={MAX_NAME}
          testId="create-pet-name"
          placeholder={t("pets.create_dialog.name_placeholder")}
          error={errors.name}
          onChange={setName}
        />

        <CountedField
          id={`${formId}-description`}
          label={t("pets.create_dialog.description_label")}
          value={description}
          max={MAX_DESCRIPTION}
          testId="create-pet-description"
          placeholder={t("pets.create_dialog.description_placeholder")}
          error={errors.description}
          onChange={setDescription}
        />

        <div>
          <p className="text-sm font-medium text-foreground">
            {t("pets.create_dialog.sheet_label")}
          </p>
          <div className="mt-1.5 flex items-center gap-4 rounded-lg border border-dashed border-border-strong p-3">
            <div className="grid h-20 w-20 shrink-0 place-items-center overflow-hidden rounded-md bg-secondary">
              {sheetUrl ? (
                <img
                  src={sheetUrl}
                  alt={t("pets.create_dialog.sheet_preview_alt")}
                  className="max-h-full max-w-full object-contain [image-rendering:pixelated]"
                />
              ) : (
                <ImageUp className="h-6 w-6 text-muted-foreground" aria-hidden />
              )}
            </div>
            <div className="min-w-0 flex-1">
              {sheet && (
                <p className="truncate text-sm font-medium text-foreground">{sheet.name}</p>
              )}
              <p className="text-xs text-muted-foreground">
                {t("pets.create_dialog.sheet_hint")}
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-2"
                onClick={() => sheetInput.current?.click()}
              >
                {sheet ? t("pets.create_dialog.sheet_change") : t("pets.create_dialog.sheet_choose")}
              </Button>
              <input
                ref={sheetInput}
                type="file"
                accept="image/png"
                className="sr-only"
                tabIndex={-1}
                data-testid="create-pet-sheet"
                aria-label={t("pets.create_dialog.sheet_label")}
                onChange={(event) => {
                  pickSheet(event.target.files?.[0]);
                  event.target.value = "";
                }}
              />
            </div>
          </div>
          {fieldError("sheet")}
        </div>

        <div>
          <p id={`${formId}-frame`} className="text-sm font-medium text-foreground">
            {t("pets.create_dialog.frame_size_label")}
          </p>
          <div
            role="radiogroup"
            aria-labelledby={`${formId}-frame`}
            className="mt-1.5 inline-flex rounded-lg border border-border bg-background p-0.5"
          >
            {FRAME_SIZES.map((size) => (
              <button
                key={size}
                type="button"
                role="radio"
                aria-checked={frameSize === size}
                data-testid={`create-pet-frame-${size}`}
                onClick={() => setFrameSize(size)}
                className={cn(
                  "rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  frameSize === size
                    ? "bg-secondary text-foreground-strong"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {t("pets.create_dialog.frame_size_option").replaceAll("{0}", String(size))}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-lg bg-secondary/60 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-medium text-foreground">
              {t("pets.create_dialog.layout_title")}
            </p>
            <a
              href={PET_TEMPLATE_URL}
              download="pet-template.png"
              data-testid="create-pet-template"
              className="inline-flex items-center gap-1.5 rounded-md text-sm font-medium text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <Download className="h-3.5 w-3.5" aria-hidden />
              {t("pets.create_dialog.template_download")}
            </a>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {t("pets.create_dialog.layout_body").replace("{0}", String(MAX_FRAMES_PER_STATE))}
          </p>
          <ol className="mt-3 flex flex-wrap gap-1.5" data-testid="create-pet-rows">
            {PET_STATES.map((state, row) => (
              <li
                key={state}
                className="flex items-center gap-1.5 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground"
              >
                <span className="font-mono text-foreground-faint">{row + 1}</span>
                {t(`pets.states.${state}`)}
              </li>
            ))}
          </ol>
        </div>

        <div>
          <p className="text-sm font-medium text-foreground">
            {t("pets.create_dialog.manifest_label")}
          </p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {t("pets.create_dialog.manifest_hint")}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {manifest ? (
              <>
                <span className="inline-flex min-w-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 py-1 text-sm text-foreground">
                  <FileJson className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                  <span className="truncate">{manifest.name}</span>
                </span>
                <Button type="button" variant="ghost" size="sm" onClick={() => setManifest(null)}>
                  {t("pets.create_dialog.manifest_remove")}
                </Button>
              </>
            ) : (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => manifestInput.current?.click()}
              >
                <FileJson aria-hidden />
                {t("pets.create_dialog.manifest_choose")}
              </Button>
            )}
            <input
              ref={manifestInput}
              type="file"
              accept=".json,application/json"
              className="sr-only"
              tabIndex={-1}
              data-testid="create-pet-manifest"
              aria-label={t("pets.create_dialog.manifest_label")}
              onChange={(event) => {
                pickManifest(event.target.files?.[0]);
                event.target.value = "";
              }}
            />
          </div>
          {fieldError("manifest")}
        </div>
      </form>
    </PetDialogFrame>
  );
}
