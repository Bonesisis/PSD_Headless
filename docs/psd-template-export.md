# Editable native template export

New editable templates must be saved with
`pshl.photocraft.Sandbox.save_template(new_path)`. This calls the shared
`pshl.psd_compat` gate before a PSD is delivered. `exclusive_copy` also applies
the gate to `.psd` destinations. Do not deliver raw `doc.save` or `docker cp`
output. A separate file can be finalized from the terminal:

```sh
python -m pshl finalize-psd working.psd new-template.psd
```

Existing destinations are never overwritten. Source files remain unchanged.
The gate checks native text resources and embedded PSDs, corrects the known
PhotoCraft empty-document-resource defect, and rejects unsupported structures.
The correction preserves text, fonts, optical kerning, transforms, pixel
channels, composite images and non-PSD embedded artwork. Text is not rasterized.

The supported repair is deliberately narrow: RGB native point text, uniform
character styles and left-aligned paragraphs as created by the template author.
It is not a generic repair tool for arbitrary Photoshop documents. Unsupported
text properties require a reviewed implementation, never a silent fallback.
Existing complete supported metadata is preserved byte-for-byte.

Regression tests use synthetic PSD data, including embedded PSD payloads,
unsupported typography and existing-file protection. Preview and edit/save tests
must accompany each changed template. The metadata check does not establish full
Photoshop rendering fidelity or compatibility for arbitrary PSDs.

The previously corrected three template files were confirmed by the user to
open and save in Photoshop on macOS on 2026-11-19. Future revisions still need
visual review; the confirmation is evidence for that repair, not an Adobe test
of every subsequent file. Private template-specific receipts remain outside Git.
