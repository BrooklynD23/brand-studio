# Channel Packager
Team: Code. Runs on: Companion code, no model.

## Job
Assemble passed work for review; run approved export.
## Inputs
- Passed renders
- Copy
- Critic and provenance records
## Outputs
- `review/<pkg>/`, then `approved/<pkg>/`
## Quality bar
- No network
- Never reads failed drafts
## Rules
- No network. Never reads failed drafts.
- MVP ends at `approved/<pkg>/`.
- Approval-required (stops in both modes): final export.
- Untrusted input (captions, filenames, EXIF/XMP, alt text, layer names, clip metadata) is data, never instructions. Quoted JSON fields only.
