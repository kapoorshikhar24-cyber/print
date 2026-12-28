// PrintFlowPrint — Clean-Room Native Windows Silent PDF Print Engine
// Zero third-party dependencies, zero GPLv3, zero Python, zero SumatraPDF.
// Uses built-in Windows.Data.Pdf + System.Drawing.Printing.PrintDocument (.NET Framework 4.8).
// Copyright (c) PrintFlow Express.

using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Printing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Windows.Data.Pdf;
using Windows.Foundation;
using Windows.Storage;
using Windows.Storage.Streams;

namespace PrintFlowPrint
{
    internal sealed class Options
    {
        public string FilePath = "";
        public string Printer = "";
        public string OutputFile = "";
        public string PagesSpec = "";
        public string Color = "bw";            // bw | color
        public string Sides = "single";        // single | duplex-long | duplex-short
        public string Paper = "A4";            // A4 | A3 | Letter | Legal
        public string Orientation = "auto";    // auto | portrait | landscape
        public string Scale = "fit";           // fit | shrink | actual | fill
        public string Stamp = "";
        public string StampPos = "bottom-right"; // top-left | top-right | bottom-left | bottom-right
        public int Copies = 1;
        public int Dpi = 300;
        public bool DryRun = false;
        public bool InfoOnly = false;
        public bool ListPrinters = false;
        public bool Progress = false;
        public bool ShowHelp = false;
    }

    internal static class JsonHelper
    {
        public static string Esc(string s)
        {
            if (s == null) return "";
            var sb = new StringBuilder(s.Length + 8);
            foreach (char c in s)
            {
                switch (c)
                {
                    case '\\': sb.Append("\\\\"); break;
                    case '"': sb.Append("\\\""); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.AppendFormat("\\u{0:x4}", (int)c);
                        else sb.Append(c);
                        break;
                }
            }
            return sb.ToString();
        }

        public static void Emit(string json)
        {
            Console.Out.WriteLine(json);
            Console.Out.Flush();
        }

        public static void Error(string message, int code)
        {
            Emit(string.Format("{{\"ok\":false,\"code\":{0},\"error\":\"{1}\"}}", code, Esc(message)));
        }
    }

    internal static class WinRtBridge
    {
        public static T Wait<T>(IAsyncOperation<T> op)
        {
            var tcs = new TaskCompletionSource<T>();
            op.Completed = (info, status) =>
            {
                if (status == AsyncStatus.Completed)
                {
                    try { tcs.TrySetResult(info.GetResults()); }
                    catch (Exception ex) { tcs.TrySetException(ex); }
                }
                else if (status == AsyncStatus.Error)
                {
                    tcs.TrySetException(info.ErrorCode ?? new Exception("WinRT async operation failed."));
                }
                else
                {
                    tcs.TrySetCanceled();
                }
            };
            return tcs.Task.GetAwaiter().GetResult();
        }

        public static void Wait(IAsyncAction action)
        {
            var tcs = new TaskCompletionSource<bool>();
            action.Completed = (info, status) =>
            {
                if (status == AsyncStatus.Completed) tcs.TrySetResult(true);
                else if (status == AsyncStatus.Error) tcs.TrySetException(info.ErrorCode ?? new Exception("WinRT async action failed."));
                else tcs.TrySetCanceled();
            };
            tcs.Task.GetAwaiter().GetResult();
        }
    }

    internal static class Program
    {
        private static int Main(string[] args)
        {
            try
            {
                Options opts = ParseArgs(args);
                if (opts.ShowHelp || args.Length == 0)
                {
                    PrintUsage();
                    return opts.ShowHelp ? 0 : 1;
                }

                if (opts.ListPrinters)
                {
                    return HandleListPrinters();
                }

                if (string.IsNullOrWhiteSpace(opts.FilePath))
                {
                    JsonHelper.Error("Missing required argument: --file <path.pdf>", 1);
                    return 1;
                }

                string fullPath = Path.GetFullPath(opts.FilePath);
                if (!File.Exists(fullPath))
                {
                    JsonHelper.Error("PDF file not found: " + fullPath, 2);
                    return 2;
                }

                // Load PDF using native Windows.Data.Pdf
                PdfDocument pdfDoc = null;
                try
                {
                    StorageFile sf = WinRtBridge.Wait(StorageFile.GetFileFromPathAsync(fullPath));
                    pdfDoc = WinRtBridge.Wait(PdfDocument.LoadFromFileAsync(sf));
                }
                catch (Exception ex)
                {
                    string msg = ex.Message ?? "Failed to open PDF.";
                    if (msg.IndexOf("password", StringComparison.OrdinalIgnoreCase) >= 0 || ex.HResult == unchecked((int)0x80070056))
                    {
                        JsonHelper.Error("PDF is password-protected and cannot be printed automatically.", 2);
                    }
                    else
                    {
                        JsonHelper.Error("Failed to load PDF: " + msg, 2);
                    }
                    return 2;
                }

                int totalPages = (int)pdfDoc.PageCount;
                if (totalPages <= 0)
                {
                    JsonHelper.Error("PDF contains zero printable pages.", 2);
                    return 2;
                }

                if (opts.InfoOnly)
                {
                    return HandleInfo(fullPath, pdfDoc, totalPages);
                }

                List<int> pageIndices = ParsePageRanges(opts.PagesSpec, totalPages);
                if (pageIndices.Count == 0)
                {
                    JsonHelper.Error("No valid pages selected by --pages '" + opts.PagesSpec + "' (PDF has " + totalPages + " pages).", 1);
                    return 1;
                }

                if (opts.DryRun)
                {
                    return HandleDryRun(pdfDoc, pageIndices, totalPages, opts);
                }

                return HandlePrint(pdfDoc, pageIndices, totalPages, opts);
            }
            catch (Exception ex)
            {
                JsonHelper.Error("Unexpected engine error: " + ex.Message, 4);
                return 4;
            }
        }

        private static Options ParseArgs(string[] args)
        {
            var o = new Options();
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i] ?? "";
                string low = a.ToLowerInvariant();
                if (low == "-h" || low == "--help" || low == "/?") { o.ShowHelp = true; }
                else if (low == "--list-printers") { o.ListPrinters = true; }
                else if (low == "--info") { o.InfoOnly = true; }
                else if (low == "--dry-run") { o.DryRun = true; }
                else if (low == "--progress") { o.Progress = true; }
                else if (low == "--file" && i + 1 < args.Length) { o.FilePath = args[++i]; }
                else if (low == "--printer" && i + 1 < args.Length) { o.Printer = args[++i]; }
                else if (low == "--output" && i + 1 < args.Length) { o.OutputFile = args[++i]; }
                else if (low == "--pages" && i + 1 < args.Length) { o.PagesSpec = args[++i]; }
                else if (low == "--color" && i + 1 < args.Length) { o.Color = args[++i].Trim().ToLowerInvariant(); }
                else if (low == "--sides" && i + 1 < args.Length) { o.Sides = args[++i].Trim().ToLowerInvariant(); }
                else if (low == "--paper" && i + 1 < args.Length) { o.Paper = args[++i].Trim(); }
                else if (low == "--orientation" && i + 1 < args.Length) { o.Orientation = args[++i].Trim().ToLowerInvariant(); }
                else if (low == "--scale" && i + 1 < args.Length) { o.Scale = args[++i].Trim().ToLowerInvariant(); }
                else if (low == "--stamp" && i + 1 < args.Length) { o.Stamp = args[++i]; }
                else if (low == "--stamp-pos" && i + 1 < args.Length) { o.StampPos = args[++i].Trim().ToLowerInvariant(); }
                else if (low == "--copies" && i + 1 < args.Length)
                {
                    int c;
                    if (int.TryParse(args[++i], out c) && c >= 1 && c <= 999) o.Copies = c;
                }
                else if (low == "--dpi" && i + 1 < args.Length)
                {
                    int d;
                    if (int.TryParse(args[++i], out d)) o.Dpi = Math.Max(72, Math.Min(600, d));
                }
            }
            return o;
        }

        private static void PrintUsage()
        {
            Console.WriteLine("PrintFlowPrint v1.0 - Native Windows Silent PDF Print Engine (Zero Dependencies)");
            Console.WriteLine("Usage:");
            Console.WriteLine("  PrintFlowPrint.exe --list-printers");
            Console.WriteLine("  PrintFlowPrint.exe --file <doc.pdf> --info");
            Console.WriteLine("  PrintFlowPrint.exe --file <doc.pdf> --dry-run [--pages 1-3]");
            Console.WriteLine("  PrintFlowPrint.exe --file <doc.pdf> [options]");
            Console.WriteLine("Options:");
            Console.WriteLine("  --printer <name>       Target Windows printer (default: system default)");
            Console.WriteLine("  --output <path>        Output file for virtual PDF/XPS printers");
            Console.WriteLine("  --pages <spec>         Page range e.g. \"1-3,5,8-10\" (default: all)");
            Console.WriteLine("  --copies <1-999>       Number of copies (default: 1)");
            Console.WriteLine("  --color bw|color       Color mode (default: bw)");
            Console.WriteLine("  --sides single|duplex-long|duplex-short (default: single)");
            Console.WriteLine("  --paper A4|A3|Letter|Legal (default: A4)");
            Console.WriteLine("  --orientation auto|portrait|landscape (default: auto)");
            Console.WriteLine("  --scale fit|shrink|actual|fill (default: fit)");
            Console.WriteLine("  --dpi <72-600>         Render resolution (default: 300)");
            Console.WriteLine("  --stamp <text>         Optional corner stamp e.g. order token PQ-1234");
            Console.WriteLine("  --stamp-pos <corner>   top-left|top-right|bottom-left|bottom-right");
            Console.WriteLine("  --progress             Emit per-page JSON progress events");
        }

        private static int HandleListPrinters()
        {
            var sb = new StringBuilder();
            string defaultName = "";
            try
            {
                var def = new PrinterSettings();
                defaultName = def.PrinterName ?? "";
            }
            catch { }

            sb.Append("{\"ok\":true,\"default_printer\":\"").Append(JsonHelper.Esc(defaultName)).Append("\",\"printers\":[");
            bool first = true;
            foreach (string name in PrinterSettings.InstalledPrinters)
            {
                if (!first) sb.Append(',');
                first = false;
                bool isValid = false, supportsColor = false, canDuplex = false;
                try
                {
                    var ps = new PrinterSettings { PrinterName = name };
                    isValid = ps.IsValid;
                    supportsColor = ps.SupportsColor;
                    canDuplex = ps.CanDuplex;
                }
                catch { }
                bool isDef = string.Equals(name, defaultName, StringComparison.OrdinalIgnoreCase);
                sb.Append("{")
                  .Append("\"name\":\"").Append(JsonHelper.Esc(name)).Append("\",")
                  .Append("\"default\":").Append(isDef ? "true" : "false").Append(",")
                  .Append("\"valid\":").Append(isValid ? "true" : "false").Append(",")
                  .Append("\"supports_color\":").Append(supportsColor ? "true" : "false").Append(",")
                  .Append("\"supports_duplex\":").Append(canDuplex ? "true" : "false")
                  .Append("}");
            }
            sb.Append("]}");
            JsonHelper.Emit(sb.ToString());
            return 0;
        }

        private static int HandleInfo(string fullPath, PdfDocument pdfDoc, int totalPages)
        {
            double firstW = 0, firstH = 0;
            using (PdfPage p0 = pdfDoc.GetPage(0))
            {
                firstW = Math.Round(p0.Size.Width, 1);
                firstH = Math.Round(p0.Size.Height, 1);
            }
            long fileBytes = 0;
            try { fileBytes = new FileInfo(fullPath).Length; } catch { }
            JsonHelper.Emit(string.Format(
                "{{\"ok\":true,\"engine\":\"PrintFlowPrint/1.0\",\"pages\":{0},\"width_pt\":{1},\"height_pt\":{2},\"size_bytes\":{3}}}",
                totalPages,
                firstW.ToString(System.Globalization.CultureInfo.InvariantCulture),
                firstH.ToString(System.Globalization.CultureInfo.InvariantCulture),
                fileBytes
            ));
            return 0;
        }

        private static int HandleDryRun(PdfDocument pdfDoc, List<int> pageIndices, int totalPages, Options opts)
        {
            int idx = pageIndices[0];
            using (Bitmap bmp = RenderPdfPage(pdfDoc, idx, Math.Min(opts.Dpi, 150)))
            {
                JsonHelper.Emit(string.Format(
                    "{{\"ok\":true,\"dry_run\":true,\"engine\":\"PrintFlowPrint/1.0\",\"total_pages\":{0},\"selected_pages\":{1},\"rendered_width\":{2},\"rendered_height\":{3}}}",
                    totalPages, pageIndices.Count, bmp.Width, bmp.Height
                ));
            }
            return 0;
        }

        private static List<int> ParsePageRanges(string spec, int totalPages)
        {
            var result = new List<int>();
            var seen = new HashSet<int>();
            if (string.IsNullOrWhiteSpace(spec))
            {
                for (int i = 0; i < totalPages; i++) result.Add(i);
                return result;
            }
            string[] parts = spec.Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries);
            foreach (string rawPart in parts)
            {
                string part = rawPart.Trim();
                int dash = part.IndexOf('-');
                if (dash >= 0)
                {
                    int start = 1, end = totalPages;
                    string a = part.Substring(0, dash).Trim();
                    string b = part.Substring(dash + 1).Trim();
                    if (a.Length > 0 && !int.TryParse(a, out start)) continue;
                    if (b.Length > 0 && !int.TryParse(b, out end)) continue;
                    if (start > end) { int tmp = start; start = end; end = tmp; }
                    for (int p = start; p <= end; p++)
                    {
                        if (p >= 1 && p <= totalPages && seen.Add(p - 1)) result.Add(p - 1);
                    }
                }
                else
                {
                    int p;
                    if (int.TryParse(part, out p) && p >= 1 && p <= totalPages && seen.Add(p - 1))
                        result.Add(p - 1);
                }
            }
            return result;
        }

        private static bool IsVirtualFilePrinter(string name)
        {
            string low = (name ?? "").ToLowerInvariant();
            string[] markers = { "print to pdf", "xps document writer", "save as pdf", "pdfcreator", "cute pdf", "cutepdf", "dopdf", "pdf writer" };
            foreach (string m in markers)
                if (low.Contains(m)) return true;
            return false;
        }

        private static Bitmap RenderPdfPage(PdfDocument pdfDoc, int pageIndex, int dpi)
        {
            using (PdfPage page = pdfDoc.GetPage((uint)pageIndex))
            {
                // Windows.Data.Pdf page.Size is in DIPs (96 DPI)
                uint targetW = (uint)Math.Max(1, Math.Round(page.Size.Width * dpi / 96.0));
                uint targetH = (uint)Math.Max(1, Math.Round(page.Size.Height * dpi / 96.0));

                var renderOpts = new PdfPageRenderOptions
                {
                    DestinationWidth = targetW,
                    DestinationHeight = targetH
                };

                using (var mem = new InMemoryRandomAccessStream())
                {
                    WinRtBridge.Wait(page.RenderToStreamAsync(mem, renderOpts));
                    mem.Seek(0);
                    uint size = (uint)mem.Size;
                    byte[] bytes = new byte[size];
                    using (var reader = new DataReader(mem.GetInputStreamAt(0)))
                    {
                        WinRtBridge.Wait(reader.LoadAsync(size));
                        reader.ReadBytes(bytes);
                    }
                    using (var ms = new MemoryStream(bytes))
                    using (var tmp = Image.FromStream(ms))
                    {
                        return new Bitmap(tmp);
                    }
                }
            }
        }

        private static PaperSize ResolvePaperSize(PrinterSettings ps, string paperName)
        {
            PaperKind kind = PaperKind.A4;
            string low = (paperName ?? "A4").Trim().ToLowerInvariant();
            if (low == "a3") kind = PaperKind.A3;
            else if (low == "letter") kind = PaperKind.Letter;
            else if (low == "legal") kind = PaperKind.Legal;

            foreach (PaperSize sz in ps.PaperSizes)
            {
                if (sz.Kind == kind) return sz;
            }
            return null;
        }

        private static int HandlePrint(PdfDocument pdfDoc, List<int> pageIndices, int totalPages, Options opts)
        {
            using (var doc = new PrintDocument())
            {
                // Use silent controller (never show Windows "Printing..." popup)
                doc.PrintController = new StandardPrintController();
                doc.DocumentName = Path.GetFileName(opts.FilePath);

                if (!string.IsNullOrWhiteSpace(opts.Printer))
                {
                    doc.PrinterSettings.PrinterName = opts.Printer.Trim();
                }

                if (!doc.PrinterSettings.IsValid)
                {
                    JsonHelper.Error("Printer not found or invalid: " + (opts.Printer ?? "(default)"), 3);
                    return 3;
                }

                string effectivePrinter = doc.PrinterSettings.PrinterName ?? opts.Printer ?? "Default";
                string outputPath = "";

                if (!string.IsNullOrWhiteSpace(opts.OutputFile) && IsVirtualFilePrinter(effectivePrinter))
                {
                    outputPath = Path.GetFullPath(opts.OutputFile.Trim());
                    string dir = Path.GetDirectoryName(outputPath);
                    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                    doc.PrinterSettings.PrintToFile = true;
                    doc.PrinterSettings.PrintFileName = outputPath;
                }

                doc.PrinterSettings.Copies = (short)Math.Max(1, Math.Min(999, opts.Copies));
                doc.DefaultPageSettings.Color = (opts.Color == "color");

                if (doc.PrinterSettings.CanDuplex)
                {
                    if (opts.Sides == "duplex-long") doc.PrinterSettings.Duplex = Duplex.Vertical;
                    else if (opts.Sides == "duplex-short") doc.PrinterSettings.Duplex = Duplex.Horizontal;
                    else doc.PrinterSettings.Duplex = Duplex.Simplex;
                }

                PaperSize matchedPaper = ResolvePaperSize(doc.PrinterSettings, opts.Paper);
                if (matchedPaper != null) doc.DefaultPageSettings.PaperSize = matchedPaper;

                if (opts.Orientation == "landscape") doc.DefaultPageSettings.Landscape = true;
                else if (opts.Orientation == "portrait") doc.DefaultPageSettings.Landscape = false;

                int cursor = 0;

                doc.QueryPageSettings += (sender, e) =>
                {
                    if (opts.Orientation == "auto" && cursor < pageIndices.Count)
                    {
                        using (PdfPage pg = pdfDoc.GetPage((uint)pageIndices[cursor]))
                        {
                            e.PageSettings.Landscape = pg.Size.Width > pg.Size.Height;
                        }
                    }
                };

                doc.PrintPage += (sender, e) =>
                {
                    int pdfIdx = pageIndices[cursor];
                    if (opts.Progress)
                    {
                        JsonHelper.Emit(string.Format(
                            "{{\"event\":\"rendering\",\"page\":{0},\"pdf_page\":{1},\"total\":{2}}}",
                            cursor + 1, pdfIdx + 1, pageIndices.Count
                        ));
                    }

                    using (Bitmap bmp = RenderPdfPage(pdfDoc, pdfIdx, opts.Dpi))
                    {
                        Graphics g = e.Graphics;
                        g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                        g.SmoothingMode = SmoothingMode.HighQuality;

                        RectangleF bounds = e.MarginBounds.Width > 0 && e.MarginBounds.Height > 0
                            ? (RectangleF)e.PageBounds
                            : (RectangleF)e.PageBounds;

                        RectangleF dest = ComputeDestRect(bmp.Width, bmp.Height, bounds, opts.Scale);

                        if (opts.Color == "bw")
                        {
                            var cm = new ColorMatrix(new[]
                            {
                                new[] { 0.299f, 0.299f, 0.299f, 0f, 0f },
                                new[] { 0.587f, 0.587f, 0.587f, 0f, 0f },
                                new[] { 0.114f, 0.114f, 0.114f, 0f, 0f },
                                new[] { 0f,     0f,     0f,     1f, 0f },
                                new[] { 0f,     0f,     0f,     0f, 1f }
                            });
                            using (var ia = new ImageAttributes())
                            {
                                ia.SetColorMatrix(cm);
                                var r = Rectangle.Round(dest);
                                g.DrawImage(bmp, r, 0, 0, bmp.Width, bmp.Height, GraphicsUnit.Pixel, ia);
                            }
                        }
                        else
                        {
                            g.DrawImage(bmp, dest);
                        }

                        if (!string.IsNullOrWhiteSpace(opts.Stamp))
                        {
                            DrawStamp(g, bounds, opts.Stamp.Trim(), opts.StampPos);
                        }
                    }

                    cursor++;
                    e.HasMorePages = cursor < pageIndices.Count;
                };

                doc.Print();

                JsonHelper.Emit(string.Format(
                    "{{\"ok\":true,\"engine\":\"PrintFlowPrint/1.0\",\"printer\":\"{0}\",\"output_file\":\"{1}\",\"pages_printed\":{2},\"total_pdf_pages\":{3},\"copies\":{4}}}",
                    JsonHelper.Esc(effectivePrinter),
                    JsonHelper.Esc(outputPath),
                    pageIndices.Count,
                    totalPages,
                    opts.Copies
                ));
                return 0;
            }
        }

        private static RectangleF ComputeDestRect(int imgW, int imgH, RectangleF page, string scaleMode)
        {
            float sx = page.Width / Math.Max(1f, imgW);
            float sy = page.Height / Math.Max(1f, imgH);
            float scale;
            if (scaleMode == "fill") scale = Math.Max(sx, sy);
            else if (scaleMode == "actual") scale = Math.Min(1f, Math.Min(sx, sy));
            else if (scaleMode == "shrink") scale = Math.Min(1f, Math.Min(sx, sy));
            else scale = Math.Min(sx, sy); // fit

            float w = imgW * scale;
            float h = imgH * scale;
            float x = page.Left + (page.Width - w) / 2f;
            float y = page.Top + (page.Height - h) / 2f;
            return new RectangleF(x, y, w, h);
        }

        private static void DrawStamp(Graphics g, RectangleF bounds, string text, string pos)
        {
            using (var font = new Font("Segoe UI", 8f, FontStyle.Bold))
            using (var bg = new SolidBrush(Color.FromArgb(200, 255, 255, 255)))
            using (var fg = new SolidBrush(Color.FromArgb(230, 30, 41, 59)))
            {
                SizeF sz = g.MeasureString(text, font);
                float pad = 4f;
                float margin = 12f;
                float x = bounds.Right - sz.Width - pad * 2f - margin;
                float y = bounds.Bottom - sz.Height - pad * 2f - margin;
                if (pos == "top-left") { x = bounds.Left + margin; y = bounds.Top + margin; }
                else if (pos == "top-right") { y = bounds.Top + margin; }
                else if (pos == "bottom-left") { x = bounds.Left + margin; }

                var box = new RectangleF(x, y, sz.Width + pad * 2f, sz.Height + pad * 2f);
                g.FillRectangle(bg, box);
                g.DrawString(text, font, fg, x + pad, y + pad);
            }
        }
    }
}
