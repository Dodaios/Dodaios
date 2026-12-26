// Build the actual store, reducer and user transcript component for a local
// replay. Unmounted routes, icons and voice catalogs need no assets here.
const path = require("node:path");
const front = path.join(process.cwd(), "dodaios/ui/web/frontend");
const modules = process.env.FRONT_MODULES || path.join(front, "node_modules");
const esbuild = require(path.join(modules, "esbuild"));
const code = `
import { createRoot } from "react-dom/client";
import { useHomeStore } from "@/store/home";
import { TranscriptLine } from "@/components/home/VoiceStage";

function Probe() {
  const lines = useHomeStore(s => s.transcript);
  return <section>{lines.filter(l => l.who === "user").map(l =>
    <TranscriptLine key={l.id} who="user" text={l.text} user />
  )}</section>;
}
createRoot(document.querySelector("main")).render(<Probe />);
window.resetProbe = () => useHomeStore.setState({ transcript: [], liveSessionId: null });
window.reportProbe = data => {
  useHomeStore.getState().ingest("VoiceTranscriptUpdated", data, Date.now());
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const el = document.querySelector("[data-who=user]:last-child > div");
    if (el?.textContent === data.text && el.getBoundingClientRect().height) {
      window.acknowledge([data.revision, el.textContent]);
    }
  }));
};
`;
if (!process.argv[2]) throw Error("Provide an output path outside the checkout.");
esbuild.build({
  stdin: { contents: code, resolveDir: front, loader: "tsx" },
  plugins: [{
    name: "skip-unmounted-lazy-routes",
    setup(build) {
      build.onResolve({ filter: /.*/ }, args =>
        args.kind === "dynamic-import" ? { path: args.path, external: true } : null);
    },
  }],
  conditions: ["production"],
  banner: { js: "const emptyGlob=()=>({})" },
  bundle: true,
  format: "iife",
  define: {
    "import.meta.glob": "emptyGlob",
    "import.meta.env.MODE": '"test"',
    "process.env.NODE_ENV": '"production"',
    "import.meta.env.DEV": "false",
    "import.meta.env.PROD": "true",
    "import.meta.env.BASE_URL": '"/"',
  },
  tsconfig: path.join(front, "tsconfig.json"),
  jsx: "automatic",
  nodePaths: [modules],
  alias: {
    "@": path.join(front, "src"),
    "virtual:i18n-partition/core/en": path.join(front, "src/i18n/locales/en.json"),
  },
  outfile: path.resolve(process.argv[2]),
  loader: { ".webp": "dataurl", ".svg": "dataurl", ".png": "dataurl", ".glb": "empty",
    ".css": "empty", ".woff2": "dataurl" },
}).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
