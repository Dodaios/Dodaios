// Per-user offline station setup. The game archive is never opened here.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("Canopy Setup")]
[assembly: AssemblyProduct("Dodaios – Canopy")]
[assembly: AssemblyCompany("Dodaios")]

internal static class Setup
{
    const string StationName = "Canopy-Station.exe";
    const string SetupName = "Canopy-Setup.exe";
    const string Receipt = ".canopy-setup";
    const string Marker = ".canopy-station";
    sealed class StationBusy : IOException { }
    static Dictionary<string, string> Words;
    static Form Window;
    static Label Caption;
    static ProgressBar Bar;
    static readonly Stopwatch Watch = Stopwatch.StartNew();

    static void ReadLanguage()
    {
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("messages.json"))
        using (var reader = new StreamReader(stream))
        {
            var locales = new JavaScriptSerializer()
                .Deserialize<Dictionary<string, Dictionary<string, string>>>(reader.ReadToEnd());
            var language = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName;
            Words = locales.ContainsKey(language) ? locales[language] : locales["en"];
        }
    }

    static void ShowProgress()
    {
        Application.EnableVisualStyles();
        Window = new Form {
            Text = Words["title"], StartPosition = FormStartPosition.CenterScreen,
            FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false,
            ClientSize = new Size(420, 108), Font = SystemFonts.MessageBoxFont,
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath)
        };
        Caption = new Label { Left = 24, Top = 24, Width = 370, Height = 28, Text = Words["progress"] };
        Bar = new ProgressBar { Left = 24, Top = 62, Width = 372, Height = 15 };
        Window.Controls.Add(Caption);
        Window.Controls.Add(Bar);
        Window.Show();
        Application.DoEvents();
    }

    static void Update(int value)
    {
        if (Window == null || (Watch.ElapsedMilliseconds < 65 && value < 100)) return;
        if (Window.IsDisposed) throw new OperationCanceledException();
        Bar.Value = Math.Min(100, value);
        if (value > 5) Caption.Text = Words["verify"];
        Application.DoEvents();
        Watch.Restart();
        if (Window.IsDisposed) throw new OperationCanceledException();
    }

    static string Hex(byte[] value)
    {
        return BitConverter.ToString(value).Replace("-", "").ToLowerInvariant();
    }

    static string HashFile(string path)
    {
        using (var stream = File.OpenRead(path))
        using (var hash = SHA256.Create()) return Hex(hash.ComputeHash(stream));
    }

    static void RejectLinks(string path)
    {
        for (string at = Path.GetFullPath(path); at != null; at = Path.GetDirectoryName(at))
        {
            try {
                if ((File.GetAttributes(at) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidDataException();
            }
            catch (FileNotFoundException) { /* Fresh destination. */ }
            catch (DirectoryNotFoundException) { /* Fresh parent. */ }
        }
    }

    static string Under(string root, string relative)
    {
        if (String.IsNullOrEmpty(relative) || Path.IsPathRooted(relative)
            || relative.IndexOf(':') >= 0) throw new InvalidDataException();
        string result = Path.GetFullPath(Path.Combine(root, relative));
        if (!result.StartsWith(Path.GetFullPath(root) + Path.DirectorySeparatorChar,
                               StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
        RejectLinks(result);
        return result;
    }

    static void UnpackLauncher(Stream source, string destination)
    {
        byte[] bytes = new BinaryReader(source).ReadBytes(Release.StationSize);
        using (var hash = SHA256.Create())
            if (bytes.Length != Release.StationSize || Hex(hash.ComputeHash(bytes)) != Release.StationHash)
                throw new InvalidDataException();
        using (var zip = new ZipArchive(new MemoryStream(bytes, false), ZipArchiveMode.Read))
        {
            foreach (var member in zip.Entries)
            {
                string name = member.FullName;
                if (name != StationName && name != "package.json"
                    && !name.StartsWith("Portal/", StringComparison.Ordinal)
                    && !name.StartsWith("station/", StringComparison.Ordinal))
                    throw new InvalidDataException();
                string path = Under(destination, name);
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (var data = member.Open())
                using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    data.CopyTo(output);
                Update(40);
            }
        }
        foreach (string required in new [] {StationName, "package.json", "Portal/index.html",
                                            "Portal/redwood.jpg", "station/server.py"})
            if (!File.Exists(Under(destination, required))) throw new InvalidDataException();
    }

    static void CopyPackage(Stream source, string destination)
    {
        using (var hash = SHA256.Create())
        using (var output = new FileStream(Under(destination, "Canopy.zip"), FileMode.CreateNew,
                                           FileAccess.Write, FileShare.None))
        {
            byte[] block = new byte[1024 * 1024];
            int count;
            while ((count = source.Read(block, 0, block.Length)) > 0) {
                hash.TransformBlock(block, 0, count, block, 0);
                output.Write(block, 0, count);
                Update(41 + (int)(56L * output.Position / Release.PackageSize));
            }
            hash.TransformFinalBlock(block, 0, 0);
            if (output.Position != Release.PackageSize || Hex(hash.Hash) != Release.PackageHash)
                throw new InvalidDataException();
            output.Flush(true);
        }
    }

    static string StageRelease(string stage)
    {
        string digest;
        using (var source = File.OpenRead(Assembly.GetExecutingAssembly().Location))
        using (var copy = new FileStream(Under(stage, SetupName), FileMode.CreateNew,
                                          FileAccess.ReadWrite, FileShare.None))
        using (var hash = SHA256.Create())
        {
            long start = source.Length - Release.PackageSize - Release.StationSize;
            if (start < 1024) throw new InvalidDataException();
            byte[] block = new byte[1024 * 1024];
            int count;
            while ((count = source.Read(block, 0, block.Length)) > 0) {
                hash.TransformBlock(block, 0, count, block, 0);
                copy.Write(block, 0, count);
                Update((int)(39L * copy.Position / source.Length));
            }
            hash.TransformFinalBlock(block, 0, 0);
            digest = Hex(hash.Hash);
            copy.Flush(true);
            if (copy.Length != source.Length) throw new InvalidDataException();

            // Verify and extract from the actual download copy. The compressed
            // game is still sealed until the player chooses Install.
            copy.Position = start;
            UnpackLauncher(copy, stage);
            CopyPackage(copy, stage);
        }
        File.WriteAllLines(Under(stage, Receipt), new [] {
            digest, HashFile(Under(stage, StationName)), HashFile(Under(stage, "package.json")),
            Release.PackageHash, Release.StationHash, Release.StationSize.ToString(CultureInfo.InvariantCulture),
            Release.PackageSize.ToString(CultureInfo.InvariantCulture)
        }, System.Text.Encoding.ASCII);
        return digest;
    }

    static bool SameStation(string current, string stage, string setupHash)
    {
        foreach (string source in Directory.GetFiles(stage, "*", SearchOption.AllDirectories)) {
            string target = Under(current, source.Substring(stage.Length + 1));
            if (!File.Exists(target) || new FileInfo(source).Length != new FileInfo(target).Length)
                return false;
            string expected = source == Path.Combine(stage, "Canopy.zip") ? Release.PackageHash :
                              source == Path.Combine(stage, SetupName) ? setupHash : HashFile(source);
            if (HashFile(target) != expected) return false;
            Update(98);
        }
        return true;
    }

    static void MoveDirectory(string source, string destination)
    {
        // A newly copied binary can still have an open operating-system handle.
        foreach (int delay in new [] { 40, 80, 160, 320, 500, 750 }) {
            try {
                Directory.Move(source, destination);
                return;
            } catch (Exception ex) {
                if (!InUse(ex)) throw;
                System.Threading.Thread.Sleep(delay);
            }
        }
        Directory.Move(source, destination);
    }

    static bool InUse(Exception error)
    {
        int code = error.HResult & 65535;
        return code == 5 || code == 32 || code == 33;
    }

    static void Publish(string root, string stage, string setupHash)
    {
        string current = Under(root, "Station");
        string previous = null;
        if (Directory.Exists(current)) {
            string mark = Under(current, Marker);
            try {
                if (!File.Exists(mark) || File.ReadAllText(mark) != "dodaios-canopy")
                    throw new InvalidDataException();
                if (SameStation(current, stage, setupHash)) return;
                previous = Under(root, "PreviousStation-" + Guid.NewGuid().ToString("N"));
                // A running station holds a shared read handle to this marker.
                // A previous launcher may instead hold the directory itself.
                using (var lease = File.Open(mark, FileMode.Open, FileAccess.Read, FileShare.None)) { }
                MoveDirectory(current, previous);
            } catch (Exception ex) {
                if (InUse(ex)) throw new StationBusy();
                throw;
            }
        }
        try {
            MoveDirectory(stage, current);
        } catch {
            if (previous != null) MoveDirectory(previous, current);
            throw;
        }
    }

    static void InstallStation(string root)
    {
        RejectLinks(root);
        Directory.CreateDirectory(root);
        using (var guard = new FileStream(Under(root, ".station.lock"), FileMode.OpenOrCreate,
                                          FileAccess.ReadWrite, FileShare.None))
        {
            string key = ".station-" + Guid.NewGuid().ToString("N");
            string stage = Under(root, key);
            Directory.CreateDirectory(stage);
            try {
                string setupHash = StageRelease(stage);
                File.WriteAllText(Under(stage, Marker), "dodaios-canopy");
                Publish(root, stage, setupHash);
            } finally {
                // Only this invocation's private staging directory can be removed.
                if (Directory.Exists(stage) && stage == Under(root, key))
                    Directory.Delete(stage, true);
            }
        }
        Update(100);
    }

#if !CANOPY_TEST
    static void AddShortcut(string target)
    {
        string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        string shortcut = Path.Combine(desktop, "Dodaios – Canopy.lnk");
        if (File.Exists(shortcut)) return; // Never replace a person's shortcut.
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(shortcut);
        link.TargetPath = target;
        link.WorkingDirectory = Path.GetDirectoryName(target);
        link.IconLocation = target + ",0";
        link.Description = "Dodaios – Canopy";
        link.Save();
    }
#endif

    [STAThread]
    static int Main(string[] args)
    {
        ReadLanguage();
#if CANOPY_TEST
        // Test binaries cannot reach the desktop, the real profile or a launcher.
        string root = Environment.GetEnvironmentVariable("CANOPY_TEST_BASE");
        if (String.IsNullOrEmpty(root) || !Path.GetFullPath(root).StartsWith(
            Path.GetFullPath(Path.GetTempPath()).TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
            return 5;
        bool quiet = true;
#else
        string appData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (String.IsNullOrEmpty(appData)) return 5;
        string root = Path.Combine(appData, "Dodaios", "Canopy");
        bool prepareOnly = Array.IndexOf(args, "--prepare-only") >= 0;
        bool noOpen = Array.IndexOf(args, "--no-open") >= 0;
        bool quiet = prepareOnly || noOpen;
#endif
        try {
            if (!quiet) ShowProgress();
#if !CANOPY_TEST
            string target = Under(root, "Station\\" + StationName);
            // An update must not bring back a shortcut that the person removed.
            bool update = prepareOnly && File.Exists(target);
#endif
            InstallStation(root);
#if !CANOPY_TEST
            try {
                if (!update) AddShortcut(target);
            } catch (Exception ex) {
                Trace.TraceWarning("Shortcut unavailable: {0}", ex.GetType().Name);
                if (!quiet) MessageBox.Show(Words["shortcut"] + "\n" + target, "Canopy");
            }
            if (!prepareOnly)
                Process.Start(new ProcessStartInfo(target, noOpen ? "--no-open" : "") {
                    UseShellExecute = false, CreateNoWindow = true,
                    WorkingDirectory = Path.GetDirectoryName(target)
                });
#endif
            return 0;
        } catch (StationBusy) {
            if (!quiet) MessageBox.Show(Words["busy"], "Canopy", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return 4;
        } catch (OperationCanceledException) {
            return 3;
        } catch (Exception ex) {
            string key = ex is InvalidDataException ? "changed" : "failed";
            if (!quiet) MessageBox.Show(Words[key], "Canopy", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return key == "changed" ? 2 : 1;
        } finally {
            if (Window != null) Window.Dispose();
        }
    }
}
