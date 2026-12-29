// Optional browser leg of scripts.bench_output_api. No persistent user profile.
const { chromium } = require("playwright-core");

async function main() {
  const [base, paths, rounds] = process.argv.slice(2);
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw Error("Loopback only");
  const browser = await chromium.launch({ args: ["--disable-background-networking"] });
  try {
    const page = await browser.newPage();
    await page.goto(base + "/bench");
    const result = await page.evaluate(async ({ routes, rounds }) => {
      const expected = new Map();
      const samples = { full: [], automatic: [] };
      const run = async (mode, record) => {
        const start = performance.now();
        const results = await Promise.all(Object.entries(routes).map(async ([name, path]) => {
          const response = mode === "full" ? await fetch(path, { cache: "no-store" }) : await fetch(path);
          if (response.status !== (name === "hidden" ? 404 : 200)) throw Error(name);
          const data = await response.json();
          return [name, data, performance.now() - start];
        }));
        for (const [name, data, latency] of results) {
          if (name === "list") {
            for (const row of data.sessions) if (row.status === "running") row.duration_s = null;
          }
          const encoded = JSON.stringify(data);
          if (!expected.has(name)) expected.set(name, encoded);
          if (expected.get(name) !== encoded) throw Error("Content changed for " + name);
          if (record && ["list", "plan", "artifacts"].includes(name)) samples[mode].push(latency);
        }
      };
      for (let i = 0; i < 3; i++) await run("automatic", false);
      for (let i = 0; i < rounds; i++) {
        const order = i % 2 ? ["automatic", "full"] : ["full", "automatic"];
        for (const mode of order) await run(mode, true);
      }
      return samples;
    }, { routes: JSON.parse(paths), rounds: Number(rounds) });
    console.log(JSON.stringify({ version: browser.version(), samples: result }));
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
