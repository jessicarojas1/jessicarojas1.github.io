/** Create a signature by drawing, typing or uploading a picture. The result is a PNG. */
import "@fontsource/caveat/latin-400.css";
import "@fontsource/dancing-script/latin-400.css";
import "@fontsource/great-vibes/latin-400.css";
import { useEffect, useRef, useState } from "react";
import { Labelled, Tabs } from "./ui";

export interface Mark { method: "typed" | "drawn" | "uploaded" | "saved"; image: string; profile_id?: string; style?: string }
export interface Saved { id: string; kind: string; is_default: boolean; image: string }
/** One shared list, because a new one on every render would restart the effect below for ever. */
export const NONE: Saved[] = [];
const STYLES = ["Dancing Script", "Caveat", "Great Vibes"];
export const picture = (image: string) => `data:image/png;base64,${image}`;
const INK = "#0b1f4d";

async function typed(text: string, font: string): Promise<string> {
  await document.fonts.load(`120px "${font}"`, text);
  const canvas = document.createElement("canvas"), g = canvas.getContext("2d")!;
  g.font = `120px "${font}"`;
  canvas.width = Math.min(1600, Math.ceil(g.measureText(text).width) + 80);
  canvas.height = 220;
  g.font = `120px "${font}"`;
  g.fillStyle = INK;
  g.textBaseline = "middle";
  g.fillText(text, 40, 110, canvas.width - 80);
  return canvas.toDataURL("image/png").split(",")[1]!;
}

function Draw({ onChange }: { onChange: (image: string | null) => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const strokes = useRef<{ x: number; y: number; p: number }[][]>([]);
  const paint = () => {
    const c = ref.current!, g = c.getContext("2d")!;
    g.clearRect(0, 0, c.width, c.height);
    g.strokeStyle = g.fillStyle = INK;
    g.lineCap = g.lineJoin = "round";
    for (const s of strokes.current) {
      if (s.length === 1) { g.beginPath(); g.arc(s[0]!.x, s[0]!.y, 3, 0, 7); g.fill(); }
      for (let i = 1; i < s.length; i++) {
        const a = s[i - 1]!, b = s[i]!, before = s[i - 2] ?? a;
        g.lineWidth = 2.5 + 5 * b.p;
        g.beginPath();
        g.moveTo((before.x + a.x) / 2, (before.y + a.y) / 2);
        g.quadraticCurveTo(a.x, a.y, (a.x + b.x) / 2, (a.y + b.y) / 2);
        g.stroke();
      }
    }
  };
  const point = (e: React.PointerEvent) => {
    const c = ref.current!, r = c.getBoundingClientRect();
    return { x: ((e.clientX - r.left) / r.width) * c.width, y: ((e.clientY - r.top) / r.height) * c.height, p: e.pointerType === "pen" ? e.pressure : 0.4 };
  };
  const done = () => onChange(strokes.current.length ? ref.current!.toDataURL("image/png").split(",")[1]! : null);
  return (
    <>
      <canvas ref={ref} width={1000} height={320} className="pad" role="img" aria-label="Drawing area. Use “Type” if you cannot draw."
        onPointerDown={(e) => { if (e.button !== 0) return; e.currentTarget.setPointerCapture(e.pointerId); strokes.current.push([point(e)]); paint(); }}
        onPointerMove={(e) => { if (!e.currentTarget.hasPointerCapture(e.pointerId)) return; strokes.current.at(-1)!.push(point(e)); paint(); }}
        onPointerUp={done} onPointerCancel={done} />
      <div className="row"><button type="button" className="btn btn-sm" onClick={() => { strokes.current.pop(); paint(); done(); }}>Undo stroke</button><button type="button" className="btn btn-sm" onClick={() => { strokes.current = []; paint(); done(); }}>Clear</button></div>
    </>
  );
}

export function SignaturePad({ kind, name, saved = NONE, onChange }: { kind: "signature" | "initials"; name: string; saved?: Saved[]; onChange: (m: Mark | null) => void }) {
  const start = kind === "initials" ? name.split(/\s+/).map((w) => w.charAt(0)).join("").slice(0, 4).toUpperCase() : name;
  const mine = saved.filter((s) => s.kind === kind);
  const [tab, setTab] = useState(mine.length ? "saved" : "typed");
  const [text, setText] = useState(start);
  const [style, setStyle] = useState(STYLES[0]!);
  const [pick, setPick] = useState(mine.find((s) => s.is_default)?.id ?? mine[0]?.id ?? null);
  const [upload, setUpload] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const emit = useRef(onChange);
  emit.current = onChange;
  useEffect(() => {
    let live = true;
    if (tab === "typed") {
      if (!text.trim()) emit.current(null);
      else void typed(text.trim(), style).then((image) => { if (live) emit.current({ method: "typed", image, style }); });
    } else if (tab === "saved") {
      const s = saved.find((x) => x.id === pick);
      emit.current(s ? { method: "saved", image: s.image, profile_id: s.id } : null);
    } else if (tab === "uploaded") emit.current(upload ? { method: "uploaded", image: upload } : null);
    else emit.current(null);
    return () => { live = false; };
  }, [tab, text, style, pick, upload, saved]);
  return (
    <div>
      <Tabs label={`How to add your ${kind}`} value={tab} onChange={setTab} items={[...(mine.length ? [["saved", "Saved"] as [string, string]] : []), ["typed", "Type"], ["drawn", "Draw"], ["uploaded", "Upload"]]} />
      {tab === "saved" && <div className="marks" role="radiogroup" aria-label="Saved">{mine.map((s, i) => <label key={s.id} className="mark"><input type="radio" name={`saved-${kind}`} checked={pick === s.id} onChange={() => setPick(s.id)} /><img src={picture(s.image)} alt={`Saved ${kind} ${i + 1}`} /></label>)}</div>}
      {tab === "typed" && (
        <>
          <Labelled label={kind === "initials" ? "Your initials" : "Your name"}><input data-quiet value={text} maxLength={kind === "initials" ? 6 : 80} onChange={(e) => setText(e.target.value)} /></Labelled>
          <div className="marks" role="radiogroup" aria-label="Style">{STYLES.map((s) => <label key={s} className="mark"><input type="radio" name={`style-${kind}`} checked={style === s} onChange={() => setStyle(s)} /><span className="script" style={{ fontFamily: `"${s}"` }}>{text || "…"}</span><span className="sr-only">{s}</span></label>)}</div>
        </>
      )}
      {tab === "drawn" && <Draw onChange={(image) => onChange(image ? { method: "drawn", image } : null)} />}
      {tab === "uploaded" && (
        <>
          <input type="file" accept="image/png,image/jpeg" aria-label={`Picture of your ${kind}`} onChange={async (e) => {
            const f = e.target.files?.[0];
            setProblem(null);
            if (!f) return setUpload(null);
            if (f.size > 2_000_000) return setProblem("Use a picture of at most 2 MB.");
            const url = await new Promise<string>((done, fail) => { const r = new FileReader(); r.onload = () => done(String(r.result)); r.onerror = () => fail(r.error); r.readAsDataURL(f); });
            setUpload(url.split(",")[1]!);
          }} />
          <p className="hint">PNG or JPEG, at most 2 MB. A transparent or white background works best.</p>
          {problem && <p className="late" role="alert">{problem}</p>}{upload && <div className="mark"><img src={picture(upload)} alt="Preview of your picture" /></div>}
        </>
      )}
    </div>
  );
}
