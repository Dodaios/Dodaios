import url from "./open-partdown.wasm?url";
import { compile, stress } from "./model";

self.onmessage = async ({ data }) => {
  try {
    const bytes = await (await fetch(url)).arrayBuffer();
    const { instance } = await WebAssembly.instantiate(bytes);
    if (data.force) {
      self.postMessage({ estimate: stress(instance, data.program, data.params, data.force) });
    } else {
      const model = compile(instance, data.program, data.params);
      self.postMessage({ model }, { transfer: [model.stl] });
    }
  } catch (error) {
    self.postMessage({ error: String(error) });
  }
};
