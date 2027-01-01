import { Maximize, PanelLeft, Search, ZoomIn, ZoomOut } from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { Auth } from "./api";
import { PdfPage, usePdf, useWidth } from "./pdf";
import type { PageSize } from "./types";
import { message } from "./ui";

async function pageText(pdf: PDFDocumentProxy, i: number): Promise<string> {
  const content = await (await pdf.getPage(i + 1)).getTextContent();
  return content.items.map((x) => ("str" in x ? x.str : "")).join(" ").toLowerCase();
}

export function Viewer({ path, auth = null, version, pages, overlay, extra }: {
  path: string; auth?: Auth; version: string; pages: PageSize[]; overlay?: (page: number, width: number) => ReactNode; extra?: ReactNode;
}) {
  const { pdf, error } = usePdf(path, auth, version);
  const [scroll, room] = useWidth<HTMLDivElement>();
  const frame = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [at, setAt] = useState(0);
  const [thumbs, setThumbs] = useState(false);
  const [find, setFind] = useState<{ text: string; hits: number[]; done: boolean } | null>(null);
  const run = useRef(0);
  const widest = Math.max(...pages.map((p) => p.width));
  const base = Math.max(240, Math.min(room - 4, 900));
  const jump = (i: number) => {
    const n = Math.max(0, Math.min(pages.length - 1, i));
    const box = scroll.current, page = box?.querySelector<HTMLElement>(`[data-page="${n}"]`);
    if (box && page) box.scrollTop = page.offsetTop - box.offsetTop - 8;
    setAt(n);
  };
  const search = async (text: string) => {
    const mine = ++run.current;
    const needle = text.trim().toLowerCase();
    if (!needle || !pdf) return setFind(null);
    const hits: number[] = [];
    setFind({ text: needle, hits, done: false });
    for (let i = 0; i < pages.length; i++) {
      const found = (await pageText(pdf, i)).includes(needle);
      if (run.current !== mine) return;
      if (found) { hits.push(i); if (hits.length === 1) jump(i); setFind({ text: needle, hits: [...hits], done: false }); }
    }
    setFind({ text: needle, hits, done: true });
  };
  useEffect(() => () => void run.current++, []);
  const step = () => { if (!find?.hits.length) return; jump(find.hits.find((h) => h > at) ?? find.hits[0]!); };
  return (
    <div className="viewer" ref={frame}>
      <div className="viewer-bar">
        <button className="icon-btn hide-sm" aria-label="Page thumbnails" aria-pressed={thumbs} onClick={() => setThumbs(!thumbs)}><PanelLeft size={18} /></button>
        <label className="row small"><span className="sr-only">Page</span>
          <input className="page-no" type="number" min={1} max={pages.length} value={at + 1} onChange={(e) => e.target.value && jump(Number(e.target.value) - 1)} /> of {pages.length}</label>
        <button className="icon-btn" aria-label="Zoom out" disabled={zoom <= 0.5} onClick={() => setZoom(zoom - 0.25)}><ZoomOut size={18} /></button>
        <span className="small" aria-live="polite">{Math.round(zoom * 100)}%</span>
        <button className="icon-btn" aria-label="Zoom in" disabled={zoom >= 4} onClick={() => setZoom(zoom + 0.25)}><ZoomIn size={18} /></button>
        <form className="row hide-sm" role="search" aria-label="This document" onSubmit={(e) => { e.preventDefault(); const text = String(new FormData(e.currentTarget).get("find")); if (find && find.text === text.trim().toLowerCase()) step(); else void search(text); }}>
          <input name="find" type="search" aria-label="Find in this document" placeholder="Find text" /><button className="icon-btn" aria-label="Find next"><Search size={18} /></button>
          <span className="small muted" role="status">{find && (find.hits.length ? `On ${find.hits.length} ${find.hits.length === 1 ? "page" : "pages"}` : find.done ? "Not found" : "Searching…")}</span>
        </form>
        <span className="row right">{extra}<button className="icon-btn hide-sm" aria-label="Full screen" onClick={() => void (document.fullscreenElement ? document.exitFullscreen() : frame.current?.requestFullscreen())}><Maximize size={18} /></button></span>
      </div>
      <div className="viewer-body">
        {thumbs ? <div className="thumbs">{pages.map((p, i) => <button key={i} aria-current={i === at} aria-label={`Go to page ${i + 1}`} onClick={() => jump(i)}><PdfPage pdf={pdf} index={i} width={104} ratio={p.height / p.width} /><span className="small">{i + 1}</span></button>)}</div> : <span />}
        <div className="viewer-scroll" ref={scroll} tabIndex={0} role="region" aria-label="Document pages"
          onScroll={(e) => {
            const box = e.currentTarget, line = box.scrollTop + box.clientHeight / 3;
            const boxes = [...box.querySelectorAll<HTMLElement>(":scope > .pdf-page")];
            const n = boxes.findLastIndex((b) => b.offsetTop - box.offsetTop <= line);
            if (n >= 0 && n !== at) setAt(n);
          }}>
          {error ? <p className="notice bad" role="alert">{message(error)}</p> : room > 0 && pages.map((p, i) => {
            const width = Math.round((p.width / widest) * base * zoom);
            return <PdfPage key={i} pdf={pdf} index={i} text width={width} ratio={p.height / p.width} label={`Page ${i + 1} of ${pages.length}`}>{overlay?.(i, width)}</PdfPage>;
          })}
        </div>
      </div>
    </div>
  );
}
