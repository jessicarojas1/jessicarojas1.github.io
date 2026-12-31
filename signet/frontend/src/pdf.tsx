/** PDF viewing. Pages are fetched in ranges and drawn only near the visible area. */
import { AnnotationMode, GlobalWorkerOptions, PDFDataRangeTransport, TextLayer, getDocument } from "pdfjs-dist";
import type { PDFDocumentProxy, PDFPageProxy } from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { send } from "./api";
import type { Auth } from "./api";

GlobalWorkerOptions.workerSrc = workerUrl;
const CHUNK = 256 * 1024;

class Ranges extends PDFDataRangeTransport {
  private stop = new AbortController();
  constructor(length: number, first: Uint8Array, private path: string, private auth: Auth, private onError: (e: unknown) => void) {
    super(length, first);
  }
  override requestDataRange(begin: number, end: number) {
    send(this.path, { headers: { Range: `bytes=${begin}-${end - 1}` }, signal: this.stop.signal }, this.auth)
      .then((r) => r.arrayBuffer())
      .then((b) => this.onDataRange(begin, new Uint8Array(b)))
      .catch((e: unknown) => { if ((e as Error).name !== "AbortError") this.onError(e); });
  }
  override abort() { this.stop.abort(); }
}

export interface Loaded { pdf: PDFDocumentProxy | null; error: unknown }

/** Open a PDF from the API. `key` changes when the contents change. */
export function usePdf(path: string | null, auth: Auth = null, key = ""): Loaded {
  const [state, setState] = useState<Loaded>({ pdf: null, error: null });
  useEffect(() => {
    setState({ pdf: null, error: null });
    if (!path) return;
    let live = true;
    let close = () => {};
    const failed = (error: unknown) => { if (live) setState((s) => ({ ...s, error })); };
    (async () => {
      const got = await send(path, { headers: { Range: `bytes=0-${CHUNK - 1}` } }, auth);
      const first = new Uint8Array(await got.arrayBuffer());
      const total = Number(/\/(\d+)$/.exec(got.headers.get("Content-Range") ?? "")?.[1] ?? first.length);
      if (!live) return;
      const base = {
        cMapUrl: "/pdfjs/cmaps/", standardFontDataUrl: "/pdfjs/standard_fonts/", iccUrl: "/pdfjs/iccs/",
        wasmUrl: "/pdfjs/wasm/", useWasm: false, enableXfa: false, isEvalSupported: false, stopAtErrors: false,
      };
      const task = getDocument(
        total <= first.length
          ? { ...base, data: first }
          : { ...base, range: new Ranges(total, first, path, auth, failed), rangeChunkSize: CHUNK, disableAutoFetch: true, disableStream: true },
      );
      close = () => void task.destroy();
      const pdf = await task.promise;
      if (live) setState({ pdf, error: null });
    })().catch(failed);
    return () => { live = false; close(); };
  }, [path, auth, key]);
  return state;
}

function Canvas({ pdf, index, width, rotate = 0 }: { pdf: PDFDocumentProxy; index: number; width: number; rotate?: number }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    let page: PDFPageProxy | null = null;
    let task: ReturnType<PDFPageProxy["render"]> | null = null;
    (async () => {
      page = await pdf.getPage(index + 1);
      if (!live) return;
      const turn = (page.rotate + rotate) % 360;
      const natural = page.getViewport({ scale: 1, rotation: turn });
      // Large pages at high zoom would exceed what browsers allow for one canvas.
      const wanted = (width / natural.width) * Math.min(window.devicePixelRatio || 1, 2);
      const scale = Math.min(wanted, Math.sqrt(16_000_000 / (natural.width * natural.height)));
      const viewport = page.getViewport({ scale, rotation: turn });
      const canvas = document.createElement("canvas");
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      task = page.render({ canvas, viewport, annotationMode: AnnotationMode.ENABLE });
      await task.promise;
      if (live) { host.current?.replaceChildren(canvas); setFailed(false); }
    })().catch((e: unknown) => {
      if (live && (e as Error).name !== "RenderingCancelledException") { console.error(e); setFailed(true); }
    });
    return () => { live = false; task?.cancel(); };
  }, [pdf, index, width, rotate]);
  return <><div ref={host} className="canvas" />{failed && <p className="page-error" role="alert">This page could not be displayed.</p>}</>;
}

/** Invisible text over the picture of the page, for selecting, copying and screen readers. */
function Words({ pdf, index, width }: { pdf: PDFDocumentProxy; index: number; width: number }) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let layer: TextLayer | null = null, live = true;
    const box = document.createElement("div");
    (async () => {
      const page = await pdf.getPage(index + 1);
      const scale = width / page.getViewport({ scale: 1 }).width;
      if (!live) return;
      box.style.setProperty("--total-scale-factor", String(scale));
      box.style.setProperty("--scale-round-x", "1px");
      box.style.setProperty("--scale-round-y", "1px");
      layer = new TextLayer({ textContentSource: page.streamTextContent(), container: box, viewport: page.getViewport({ scale }) });
      await layer.render();
      if (live) host.current?.replaceChildren(...box.childNodes);
      if (live && host.current) host.current.style.cssText = box.style.cssText;
    })().catch((e: unknown) => { if (live) console.error(e); });
    return () => { live = false; layer?.cancel(); };
  }, [pdf, index, width]);
  return <div ref={host} className="textLayer" />;
}

/** One page box with the right proportions. It is drawn once it comes close to the viewport. */
export function PdfPage({ pdf, index, width, ratio, rotate, children, label, eager, text }: {
  pdf: PDFDocumentProxy | null; index: number; width: number; ratio: number; rotate?: number; children?: ReactNode; label?: string; eager?: boolean; text?: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(!!eager);
  useEffect(() => {
    if (eager) return;
    const watch = new IntersectionObserver(([e]) => setNear(e!.isIntersecting), { rootMargin: "900px 0px" });
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, [eager]);
  return (
    <div ref={box} className="pdf-page" data-page={index} style={{ width, height: width * ratio }} role="group" aria-label={label ?? `Page ${index + 1}`}>
      {near && pdf && <Canvas pdf={pdf} index={index} width={width} rotate={rotate} />}
      {near && pdf && text && <Words pdf={pdf} index={index} width={width} />}
      {children}
    </div>
  );
}

/** Width of an element, for fitting pages. */
export function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const watch = new ResizeObserver(([e]) => setWidth(Math.floor(e!.contentRect.width)));
    watch.observe(ref.current);
    return () => watch.disconnect();
  }, []);
  return [ref, width];
}
