# PrintFlowPrint (`PrintFlowPrint.exe`)

A **22.5 KB**, 100% clean-room, native Windows silent PDF print engine owned entirely by PrintFlow Express.

- **Zero SumatraPDF / Zero GPLv3 / Zero Python / Zero Qt / Zero NuGet packages**
- Built on Windows' built-in `Windows.Data.Pdf` + `System.Drawing.Printing.PrintDocument` (.NET Framework 4.8)
- Runs directly on Windows 10 and Windows 11 PCs

## Files
- `PrintFlowPrint.cs` — Full C# source code
- `build.ps1` — One-command build script using built-in Windows `csc.exe`
- `PrintFlowPrint.exe` — Compiled native executable (also copied to `../Share_Agent/PrintFlowPrint.exe`)

## Rebuild
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

## CLI Usage
```powershell
# List installed printers and capabilities (JSON)
.\PrintFlowPrint.exe --list-printers

# Inspect a PDF without printing (page count, size)
.\PrintFlowPrint.exe --file "C:\path\doc.pdf" --info

# Dry-run render check (no paper used)
.\PrintFlowPrint.exe --file "C:\path\doc.pdf" --dry-run --pages "1-2"

# Silent print with page range, B&W, order token stamp & live progress JSON
.\PrintFlowPrint.exe --file "C:\path\doc.pdf" `
  --printer "HP HP Laser 103 107 108" `
  --pages "1-3,5" `
  --copies 2 `
  --color bw `
  --sides single `
  --paper A4 `
  --orientation auto `
  --scale fit `
  --dpi 300 `
  --stamp "PQ-1234" `
  --stamp-pos bottom-right `
  --progress
```

## Supported Flags
| Flag | Values | Default |
|---|---|---|
| `--file <path>` | Path to PDF file | required |
| `--printer <name>` | Target Windows printer | system default |
| `--output <path>` | Output file for virtual PDF/XPS printers (bypasses Save As dialog) | none |
| `--pages <spec>` | e.g. `"1-3,5,8-10"` | all pages |
| `--copies <1-999>` | Integer copy count | `1` |
| `--color` | `bw` \| `color` | `bw` |
| `--sides` | `single` \| `duplex-long` \| `duplex-short` | `single` |
| `--paper` | `A4` \| `A3` \| `Letter` \| `Legal` | `A4` |
| `--orientation` | `auto` \| `portrait` \| `landscape` | `auto` |
| `--scale` | `fit` \| `shrink` \| `actual` \| `fill` | `fit` |
| `--dpi` | `72`–`600` | `300` |
| `--stamp <text>` | Optional corner text stamp (e.g. order token) | none |
| `--stamp-pos` | `top-left` \| `top-right` \| `bottom-left` \| `bottom-right` | `bottom-right` |
| `--progress` | Emit per-page JSON progress events | off |
| `--dry-run` | Verify rendering without touching printer | off |
| `--info` | Return PDF metadata JSON without printing | off |
| `--list-printers` | List all installed printers and capabilities | off |

## Exit Codes
- `0` — Success
- `1` — Invalid/missing arguments or empty page selection
- `2` — PDF not found, corrupted, or password-protected
- `3` — Printer not found or invalid
- `4` — Unexpected render/print failure
