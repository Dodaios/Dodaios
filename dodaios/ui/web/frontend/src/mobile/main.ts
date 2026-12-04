/**
 * Entry of the phone companion (m/index.html → /m/).
 *
 * Reads the pairing code from the URL fragment (and removes it from the
 * address so it is never bookmarked or shared), registers the service worker
 * when the context is secure, and starts the app.
 */
import "./mobile.css";
import { MobileApi, TOKEN_KEY, pairingCodeFromHash, safeStorage, type Storage } from "./api";
import { PhoneApp, type AppOptions } from "./app";
import { pickLanguage, setLanguage } from "./strings";

async function registerWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return null;
  try {
    return await navigator.serviceWorker.register("/m/sw.js", { scope: "/m/" });
  } catch {
    // Registration can fail on self-signed certificates or restricted mobile browsers;
    // the phone app continues working without background push.
    return null;
  }
}

async function boot(): Promise<void> {
  const lang = pickLanguage(navigator.languages?.length ? navigator.languages : [navigator.language]);
  setLanguage(lang);
  document.documentElement.lang = lang === "zh" ? "zh-CN" : lang === "pt" ? "pt-PT" : lang;
  const code = pairingCodeFromHash(window.location.hash);
  if (code) history.replaceState(null, "", window.location.pathname);
  const root = document.getElementById("app");
  if (!root) return;

  const baseStorage = safeStorage();
  let registrationPromise: Promise<ServiceWorkerRegistration | null> | null = null;
  const options: AppOptions = {
    root,
    api: null as unknown as MobileApi,
    pairingCode: code,
    registration: null,
  };
  const ensureWorker = (): Promise<ServiceWorkerRegistration | null> => {
    if (!registrationPromise) {
      registrationPromise = registerWorker().then((reg) => {
        options.registration = reg;
        return reg;
      });
    }
    return registrationPromise;
  };

  // Defer service worker installation until after pairing succeeds (device
  // token present), so an unpaired visit never installs a persistent worker.
  const storage: Storage = {
    getItem: (key) => baseStorage.getItem(key),
    setItem: (key, value) => {
      baseStorage.setItem(key, value);
      if (key === TOKEN_KEY && value) {
        void ensureWorker();
      }
    },
    removeItem: (key) => baseStorage.removeItem(key),
  };

  const api = new MobileApi(storage);
  options.api = api;
  if (api.token) {
    await ensureWorker();
  }
  const app = new PhoneApp(options);
  await app.start();
}

void boot();
