# Plugin rules

- **Import vosk only through `plugins/wake/vosk_native.import_vosk()`** (#1080). `vosk`
  prepends its DLL folder to `PATH` before it loads the library, and a failed import is
  not cached. Each wake-loop retry added the folder again until `PATH` passed Windows'
  32,767-character limit and every spawn failed with `WinError 8`. `import_vosk()` restores
  `PATH` after a failure and remembers it for five minutes. No other vosk import exists
  in `dodaios/` today; no gate stops a new one.
