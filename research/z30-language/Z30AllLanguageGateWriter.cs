// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using PortableDeviceLib;
using CameraControl.Devices;
using CameraControl.Devices.Classes;


// Windows WPD, Nikon Z 30 C 1.20. Only the language menu flag is requested.
// The camera may also advance its block generation. Never set the sales region.
internal static class Z30AllLanguageGateWriter
{
    private const int Key8Length = 0x1FFFC;
    private const int GenerationOffset = Key8Length - 4;
    private const int GateOffset = 0x10;
    private const string Confirmation = "ENABLE_AND_COMMIT_ALL_LANGUAGE_MENU";

    internal interface ISession
    {
        void Enter();
        void Leave();
        byte[] ReadRegion();
        byte ReadGate();
        byte[] ReadBlock();
        void Stage();
        void Commit();
    }

    private sealed class RawCamera : BaseMTPCamera, ISession
    {
        private uint ExecuteNoDataFive(int operation,
            uint parameter1, uint parameter2, uint parameter3,
            uint parameter4, uint parameter5)
        {
            bool restartTimer = _timer != null && _timer.Enabled;
            if (_timer != null) _timer.Stop();
            try
            {
                return FiveParameterWpd.ExecuteNoData(
                    StillImageDevice, operation,
                    parameter1, parameter2, parameter3, parameter4, parameter5);
            }
            finally
            {
                if (restartTimer && _timer != null) _timer.Start();
            }
        }

        private MTPDataResponse ExecuteReadDataFive(int operation,
            uint parameter1, uint parameter2, uint parameter3,
            uint parameter4, uint parameter5)
        {
            bool restartTimer = _timer != null && _timer.Enabled;
            if (_timer != null) _timer.Stop();
            try
            {
                return FiveParameterWpd.ExecuteReadData(
                    StillImageDevice, operation,
                    parameter1, parameter2, parameter3, parameter4, parameter5);
            }
            finally
            {
                if (restartTimer && _timer != null) _timer.Start();
            }
        }

        public void Stage()
        {
            bool restartTimer = _timer != null && _timer.Enabled;
            if (_timer != null) _timer.Stop();
            try
            {
                Check("F02E", FiveParameterWpd.StageLanguage(StillImageDevice));
            }
            finally
            {
                if (restartTimer) _timer.Start();
            }
        }

        private static void Check(string operation, uint code)
        {
            Console.WriteLine("{0} response=0x{1:X4}", operation, code);
            if (code != 0x2001)
                throw new IOException(operation + " failed. Do not repeat a write.");
        }

        public void Enter() { Check("F001", ExecuteNoDataFive(0x94FD, 0xF001, 0, 0, 0, 0)); }
        public void Leave() { Check("F002", ExecuteNoDataFive(0x94FD, 0xF002, 0, 0, 0, 0)); }
        public void Commit() { Check("F030", ExecuteNoDataFive(0x94FD, 0xF030, 0, 0, 0, 0)); }

        private byte[] ReadExact(uint command, uint offset, uint length, int expected)
        {
            MTPDataResponse reply = ExecuteReadDataFive(0x94FF, command, offset, length, 0, 0);
            if (reply == null || reply.ErrorCode != 0x2001 || reply.Data == null ||
                reply.Data.Length != expected)
                throw new IOException("Failed or short read for " + command.ToString("X4"));
            return (byte[])reply.Data.Clone();
        }

        public byte[] ReadRegion() { return ReadExact(0xF006, 0, 0, 4); }
        public byte ReadGate() { return ReadExact(0xF02D, GateOffset, 1, 1)[0]; }
        public byte[] ReadBlock() { return ReadExact(0xF02D, 0, Key8Length, Key8Length); }
    }

    private sealed class Reader
    {
        private readonly byte[] data;
        public int Position { get; private set; }
        public Reader(byte[] bytes) { data = bytes ?? new byte[0]; }
        private void Need(int count)
        {
            if (Position + count > data.Length) throw new EndOfStreamException();
        }
        public byte U8() { Need(1); return data[Position++]; }
        public ushort U16()
        {
            Need(2);
            ushort value = BitConverter.ToUInt16(data, Position);
            Position += 2;
            return value;
        }
        public uint U32()
        {
            Need(4);
            uint value = BitConverter.ToUInt32(data, Position);
            Position += 4;
            return value;
        }
        public string PtpString()
        {
            int chars = U8();
            if (chars == 0) return "";
            Need(chars * 2);
            string value = Encoding.Unicode.GetString(data, Position, chars * 2).TrimEnd('\0');
            Position += chars * 2;
            return value;
        }
        public ushort[] U16Array()
        {
            uint count = U32();
            if (count > 65535) throw new InvalidDataException("implausible PTP array count");
            ushort[] values = new ushort[count];
            for (int i = 0; i < values.Length; i++) values[i] = U16();
            return values;
        }
    }

    private sealed class DeviceInfo
    {
        public string Manufacturer;
        public string Model;
        public string Version;
    }

    private static DeviceInfo ReadDeviceInfo(BaseMTPCamera camera)
    {
        MTPDataResponse response = camera.ExecuteReadDataEx(0x1001);
        if (response == null || response.ErrorCode != 0x2001 || response.Data == null)
            throw new InvalidOperationException("GetDeviceInfo failed");
        Reader r = new Reader(response.Data);
        r.U16();
        r.U32();
        r.U16();
        r.PtpString();
        r.U16();
        r.U16Array();
        r.U16Array();
        r.U16Array();
        r.U16Array();
        r.U16Array();
        string manufacturer = r.PtpString();
        string model = r.PtpString();
        string version = r.PtpString();
        r.PtpString(); // serial is intentionally discarded
        return new DeviceInfo
        {
            Manufacturer = manufacturer,
            Model = model,
            Version = version
        };
    }

    internal static string Sha256(byte[] data)
    {
        using (SHA256 sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "");
    }

    internal static bool Supported(string manufacturer, string model, string version)
    {
        return manufacturer == "Nikon Corporation" && model == "Z 30" && version == "V1.20";
    }

    internal static bool Parse(string[] args, out string expected)
    {
        expected = null;
        if (args.Length == 1 && args[0] == "--preflight") return true;
        if (args.Length != 5 || args[0] != "--stock-c120" ||
            args[1] != "--expected-sha256" || args[2].Length != 64 ||
            !args[2].All(Uri.IsHexDigit) || args[3] != "--confirm" || args[4] != Confirmation)
            return false;
        expected = args[2].ToUpperInvariant();
        return true;
    }

    private static bool MatchesBaseline(byte[] region, byte[] block)
    {
        // Bound writes to the only region and language pair observed in this experiment.
        return region.Length == 4 && region[0] == 2 && region[1] == 22 &&
            block.Length == Key8Length && block[GateOffset] == 0 &&
            BitConverter.ToUInt32(block, GenerationOffset) == 1;
    }

    internal static bool IsExpectedGateStage(byte[] before, byte[] after)
    {
        if (before == null || after == null ||
            before.Length != Key8Length || after.Length != Key8Length ||
            before[GateOffset] != 0 || after[GateOffset] != 1 ||
            BitConverter.ToUInt32(before, GenerationOffset) != 1)
            return false;

        // F02E can also advance the camera's little-endian block counter.
        uint counter = BitConverter.ToUInt32(after, GenerationOffset);
        if (counter != 1 && counter != 2) return false;
        for (int i = 0; i < GenerationOffset; i++)
            if (i != GateOffset && before[i] != after[i]) return false;
        return true;
    }

    private static void SaveAndVerify(string directory, string name, byte[] block)
    {
        string file = Path.Combine(directory, name);
        using (FileStream stream = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
            stream.Write(block, 0, block.Length);
            stream.Flush(true);
        }
        if (!File.ReadAllBytes(file).SequenceEqual(block))
            throw new IOException("Backup readback mismatch: " + name);
    }

    private static byte[] Snapshot(ISession camera, out byte[] region)
    {
        region = camera.ReadRegion();
        byte gate = camera.ReadGate();
        byte[] block = camera.ReadBlock();
        if (region.Length != 4 || block.Length != Key8Length || block[GateOffset] != gate)
            throw new InvalidDataException("Short read or inconsistent language flag.");
        Console.WriteLine("key8[0x10]=0x{0:X2} region={1} key47-language={2} generation={3}",
            gate, region[0], region[1], BitConverter.ToUInt32(block, GenerationOffset));
        Console.WriteLine("Full key 8: bytes={0} SHA256={1}", block.Length, Sha256(block));
        return block;
    }

    internal static void RunSession(ISession camera, string expectedHash, string backupRoot)
    {
        byte[] region, staged;
        camera.Enter();
        try
        {
            byte[] before = Snapshot(camera, out region);
            bool matches = MatchesBaseline(region, before);
            if (expectedHash == null)
            {
                Console.WriteLine(matches ? "Matches observed baseline." : "Outside observed baseline. Stop.");
                return;
            }
            if (!matches || expectedHash != Sha256(before))
                throw new InvalidDataException("Different camera state or preflight hash. No write sent.");
            if (String.IsNullOrEmpty(backupRoot) || !Path.IsPathRooted(backupRoot))
                throw new IOException("Missing backup location. No write sent.");

            string dir = Path.Combine(backupRoot, Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            SaveAndVerify(dir, "key8-before.bin", before);
            SaveAndVerify(dir, "key47-before.bin", region);
            Console.WriteLine("Backup verified: " + dir);

            // No automatic retries, even after Busy or a transport failure.
            camera.Stage();
            if (camera.ReadGate() != 1)
                throw new InvalidDataException("Staged flag was not 1. No commit sent.");
            staged = camera.ReadBlock();
            if (!IsExpectedGateStage(before, staged))
                throw new InvalidDataException("Unexpected change in key 8. No commit sent.");
            Thread.Sleep(250);
            if (!staged.SequenceEqual(camera.ReadBlock()) || !region.SequenceEqual(camera.ReadRegion()))
                throw new InvalidDataException("Staged data or region changed. No commit sent.");
            SaveAndVerify(dir, "key8-staged.bin", staged);
            Console.WriteLine("Validated staged SHA256=" + Sha256(staged));
            camera.Commit();
        }
        finally
        {
            camera.Leave();
        }

        // A fresh service session is distinct from the later power-cycle/menu check.
        camera.Enter();
        try
        {
            byte[] verifiedRegion;
            byte[] verified = Snapshot(camera, out verifiedRegion);
            if (!verified.SequenceEqual(staged) || !verifiedRegion.SequenceEqual(region))
                throw new InvalidDataException("Readback mismatch after commit. Keep the backup.");
        }
        finally
        {
            camera.Leave();
        }
    }

    private static void Run(string expected)
    {
        PortableDeviceCollection devices = PortableDeviceCollection.Instance ??
            PortableDeviceCollection.CreateInstance("Z30AllLanguageGateWriter", 1, 0);
        devices.AutoConnectToPortableDevice = false;
        devices.RefreshDevices();
        string[] ids = devices.DeviceIds == null ? new string[0] : devices.DeviceIds.ToArray();
        string[] nikonIds = ids.Where(id =>
            id.IndexOf("VID_04B0", StringComparison.OrdinalIgnoreCase) >= 0).ToArray();
        if (nikonIds.Length != 1)
            throw new InvalidOperationException("Connect exactly one Nikon WPD device.");

        RawCamera camera = new RawCamera();
        if (!camera.Init(new DeviceDescriptor { WpdId = nikonIds[0] }))
            throw new InvalidOperationException("Camera initialization failed.");
        try
        {
            DeviceInfo info = ReadDeviceInfo(camera);
            Console.WriteLine("Camera={0} / {1} / {2}", info.Manufacturer, info.Model, info.Version);
            if (!Supported(info.Manufacturer, info.Model, info.Version))
                throw new InvalidOperationException("Expected Nikon Z 30 V1.20. No service command sent.");
            // The USB version alone cannot distinguish stock firmware from WL.
            string root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            RunSession(camera, expected, String.IsNullOrEmpty(root) ? null :
                Path.Combine(root, "WonderLantern", "Z30-Language"));
        }
        finally
        {
            try { camera.StopEventTimer(); }
            finally { camera.Close(); }
        }
    }

    public static int Main(string[] args)
    {
        string expected;
        if (!Parse(args, out expected))
        {
            Console.Error.WriteLine("Use --preflight first. See README.md for the stock C 1.20 procedure.");
            return 64;
        }
        int result = 1;
        try
        {
            Run(expected);
            Console.WriteLine(expected == null ? "Preflight complete. No configuration written." :
                "Verified across sessions. Restart normally and check the Language menu.");
            result = 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            Console.Error.WriteLine("Stop. Keep any backup. Do not retry a write or assume rollback.");
        }
        // PortableDeviceLib starts a foreground worker thread. Exit after cleanup.
        Environment.Exit(result);
        return result;
    }
}
