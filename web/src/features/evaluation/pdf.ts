import type { PairedDeltaRow } from "./evaluationHelpers";
// Encode one high-resolution JPEG per A4 page, entirely in this browser.
export function pdf(images: Blob[]) {
  const parts: BlobPart[] = [],
    offsets = [0];
  let size = 0;
  function put(data: Blob | string) {
    parts.push(data);
    size += typeof data === "string" ? data.length : data.size;
  }
  function obj(s: string) {
    offsets.push(size);
    put(offsets.length - 1 + " 0 obj\n" + s + "\n");
  }
  function end() {
    put("endobj\n");
  }
  put("%PDF-1.4\n");
  obj("<< /Type /Catalog /Pages 2 0 R >>");
  end();
  obj(
    "<< /Type /Pages /Count " +
      images.length +
      " /Kids [" +
      images.map((_, i) => 3 + i * 3 + " 0 R").join(" ") +
      "] >>",
  );
  end();
  images.forEach((img, i) => {
    const id = 3 + i * 3,
      draw = "q 595 0 0 842 0 0 cm /I Do Q\n";
    obj(
      "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /I " +
        (id + 2) +
        " 0 R >> >> /Contents " +
        (id + 1) +
        " 0 R >>",
    );
    end();
    obj("<< /Length " + draw.length + " >>\nstream");
    put(draw + "endstream\n");
    end();
    obj(
      "<< /Type /XObject /Subtype /Image /Width 1785 /Height 2526 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " +
        img.size +
        " >>\nstream",
    );
    put(img);
    put("\nendstream\n");
    end();
  });
  const start = size;
  put("xref\n0 " + offsets.length + "\n0000000000 65535 f \n");
  offsets.slice(1).forEach((x) => put(String(x).padStart(10, "0") + " 00000 n \n"));
  put("trailer\n<< /Size " + offsets.length + " /Root 1 0 R >>\nstartxref\n" + start + "\n%%EOF\n");
  return new Blob(parts, { type: "application/pdf" });
}

// Rasterize with the browser's installed Chinese fonts; no requests for fonts or chart services.
export async function renderPdf(lines: string[], metrics: PairedDeltaRow[]) {
  const pages: Blob[] = [];
  const c = document.createElement("canvas");
  c.width = 1785;
  c.height = 2526;
  const g = c.getContext("2d")!;
  g.scale(3, 3);
  const ink = "#123449",
    teal = "#087b70",
    bad = "#a53719";
  const text = (s: string, x: number, y: number, size = 10, color = ink) => {
    g.fillStyle = color;
    g.font = size + 'px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
    g.fillText(s, x, y);
  };
  function begin() {
    g.fillStyle = "white";
    g.fillRect(0, 0, 595, 842);
    g.fillStyle = ink;
    g.fillRect(0, 0, 595, 72);
    text("港区电动集卡  /  调度与充电评估报告", 36, 42, 17, "white");
    text("PORT EV     /     " + String(pages.length + 1).padStart(2, "0"), 470, 42, 10, "#84dfd3");
    text("配对实验   ·   退步项以橙色标示   ·   详细原值见同一作业的 JSON 与 CSV", 36, 815, 9);
  }
  async function finish() {
    const image = await new Promise<Blob>((resolve, reject) =>
      c.toBlob(
        (b) => (b ? resolve(b) : reject(Error("Canvas encoding failed"))),
        "image/jpeg",
        0.94,
      ),
    );
    pages.push(image);
  }
  begin();
  let y = 104;
  for (const [index, line] of lines.entries()) {
    const heading = line.startsWith("#"),
      warning = line.startsWith("!");
    let remaining = heading || warning ? line.slice(1) : line;
    const size = heading ? 13 : 10;
    const color = warning ? bad : heading ? teal : ink;
    if (heading) y += 10;
    while (remaining) {
      if (y > (heading ? 742 : 780)) {
        await finish();
        begin();
        y = 104;
      }
      g.font = size + 'px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
      let length = Math.min(remaining.length, 96);
      while (length > 1 && g.measureText(remaining.slice(0, length)).width > 515) length--;
      text(remaining.slice(0, length), 36, y, size, color);
      remaining = remaining.slice(length);
      y += heading ? 25 : 18;
    }
    if (index === 3) {
      text("全样本差值  /  左退步、右改善，按各指标最大绝对差分别缩放", 36, y + 12, 10, teal);
      y += 34;
      for (const r of metrics) {
        const color = r.unfavorable ? bad : teal;
        const width =
          (90 * Math.abs(r.mean)) /
          Math.max(Math.abs(r.min), Math.abs(r.max), Math.abs(r.mean), 1e-9);
        text(r.label, 36, y);
        g.fillStyle = "#b6c7cd";
        g.fillRect(305, y - 12, 1, 16);
        g.fillStyle = color;
        g.fillRect(r.unfavorable ? 305 - width : 305, y - 9, width, 7);
        text(r.mean.toFixed(3) + " " + (r.unit === "%" ? "百分点" : r.unit), 420, y, 10, color);
        y += 20;
      }
    }
  }
  await finish();
  return pdf(pages);
}
