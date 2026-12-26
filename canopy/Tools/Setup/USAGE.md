# Canopy offline release

Use Python 3.11 or newer. The Windows builder uses PyInstaller, aiohttp and
the system .NET Framework 4 compiler. Pillow adds the application icon when
available. Build inputs are the cooked Windows directory and a Scene directory
containing the exported .cny files. Use a fresh output directory for each build.

~~~powershell
python Tools/bundle.py --windows 'D:\Cook\Windows' --scene 'D:\Exports\Scene' --version 1.0.0 --out 'D:\Releases\Canopy-1'
python Tools/bundle.py --reuse-package 'D:\Releases\Canopy-1\Station\Canopy.zip' --out 'D:\Releases\Canopy-2'
~~~

The second command reuses the previous release's verified archive and adjacent
package.json, including its original version. Use the first command whenever
the game or scene files change. The optional --archive-only switch builds the
archive and its inventory before the station is ready.

## Windows

Distribute Canopy-Setup.exe from a trusted source. Canopy-Setup.exe.sha256
contains its SHA-256 digest. The executable is unsigned. Hashes detect changed
bytes. Publisher identity requires an independent trusted distribution channel.

The setup stages the local launcher, compressed package and a complete copy of
Canopy-Setup.exe together under the current user's LocalAppData\Dodaios\Canopy.
Allow space for both the offline archive and installer, in addition to the game
files extracted later. Once verified, the new Station directory replaces the
previous release. Setup creates the Dodaios – Canopy desktop shortcut and starts
the station. No startup task or service is created.
The setup option --prepare-only installs the station without launching it.
The option --no-open starts it without opening a browser.

Identical releases can reuse the running station. To update or repair it, choose
**Quit Canopy** on the welcome screen, then run setup. The installer leaves an
active station alone and returns code 4 when a replacement is blocked. On older
versions without that button, run setup before opening Canopy after signing in
to Windows.

The optional desktop integration can also provide the installer before the
station is installed. A deployment can place the trusted installer at
`%LOCALAPPDATA%\Dodaios\Packages\Canopy\<sha256>\Canopy-Setup.exe`.
Use the lower-case SHA-256 printed by `Tools/verify_release.py`. The app has an
independently pinned installer size and digest. It verifies the copy and
never starts the installer itself. The explicit desktop start action checks
the application, inventory and player files against a separate release pin.
Only the installed station can start. The action accepts no path or arguments.

The frozen station offers only its own Station\Canopy-Setup.exe. At startup it
binds the local checksum receipt to its build-time package and inventory hashes.
Before serving a download it also checks the entire installer, the embedded
launcher against the running executable, and the compressed game payload. A
missing or altered copy disables that download until a trusted setup is rerun.

The optional UTF-8 data-path.txt beside the Station directory specifies a local
absolute data directory. It contains only the directory name on one line.
It is outside the release. The application uses its own default when omitted.

The user's install action extracts the verified package into Runtime. Removal
preserves the offline package, station and data-path.txt. History.sqlite,
Models and Incoming remain outside both Station and Runtime. Modified files
and saves under a retired Runtime stay in Preserved-* beside Runtime. They are
not automatically imported into the next game release. A replaced station is
retained in PreviousStation-*. Only the current release's verified files are
removed.

## Portable station

Build on the [target operating system](../../Docs/Build.md). A Linux or Mac
station reads the archive alongside its release, bound to the expected
manifest and package digests. The default local workspace holds runtime files,
incoming assets, history and user edits. Keep the release tree together.

The `--portable` bundle includes the source launcher. From its `Station`
directory, a prepared Python environment can run the local player with
`python -B -m station.server --port 7820`. Use `--no-open` to keep the
browser closed. A native game package is required for each platform and
processor family. The Windows setup is only for Windows x64.

## Verification

Run the following command at the repository root.
~~~sh
python -m unittest Tests.test_install
~~~
The compiled integration test runs a test-only bootstrapper under a temporary
directory. Its desktop shortcut and launcher code are compiled out.
