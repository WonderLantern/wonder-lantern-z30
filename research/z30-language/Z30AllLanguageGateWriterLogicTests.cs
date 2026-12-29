// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// This entry point uses only synthetic data and a temporary directory.
using System;
using System.IO;
using System.Linq;
using Writer = Z30AllLanguageGateWriter;

internal static class Z30AllLanguageGateWriterLogicTests
{
    private static int cases;

    private static void Check(bool ok, string why)
    {
        if (!ok) throw new Exception(why);
    }

    private sealed class FakeCamera : Writer.ISession
    {
        public readonly byte[] Region = { 2, 22, 0, 0 };
        public readonly byte[] Current = new byte[0x1FFFC];
        public int Enters, Leaves, Stages, Commits;
        private int reads;
        private readonly string fault;
        private readonly string root;

        public FakeCamera(string scenario, string directory)
        {
            root = directory;
            fault = scenario;
            Current[0x1FFF8] = 1;
        }

        public void Enter() { Enters++; }
        public void Leave()
        {
            Leaves++;
            if (fault == "leave") throw new IOException("session exit failed");
        }

        public byte[] ReadRegion()
        {
            byte[] copy = (byte[])Region.Clone();
            if ((fault == "region changed" && Stages > 0) ||
                (fault == "region after commit" && Enters == 2)) copy[0]++;
            return copy;
        }

        public byte ReadGate()
        {
            if (fault == "inconsistent" || (Stages > 0 && fault == "flag")) return 7;
            return Current[0x10];
        }

        public byte[] ReadBlock()
        {
            reads++;
            if (fault == "short") return new byte[20];
            byte[] copy = (byte[])Current.Clone();
            if ((fault == "unstable" && reads == 3) ||
                (fault == "readback" && Enters == 2)) copy[32] = 1;
            return copy;
        }

        private void CheckBackup(string name, byte[] bytes)
        {
            string path = Path.Combine(Directory.GetDirectories(root).Single(), name);
            Check(File.ReadAllBytes(path).SequenceEqual(bytes), "bad or missing " + name);
        }

        public void Stage()
        {
            Stages++;
            CheckBackup("key8-before.bin", Current);
            CheckBackup("key47-before.bin", Region);
            if (fault == "busy") throw new IOException("busy");
            Current[0x10] = 1;
            if (fault != "flag only") Current[0x1FFF8] = 2;
            if (fault == "extra") Current[32] = 4;
            if (fault == "counter") Current[0x1FFF9] = 1;
        }

        public void Commit()
        {
            Commits++;
            CheckBackup("key8-staged.bin", Current);
            if (fault == "commit") throw new IOException("commit response lost");
        }
    }

    private static void Case(string root, string name, bool success, int stages, int commits, int sessions)
    {
        string directory = Path.Combine(root, name);
        FakeCamera camera = new FakeCamera(name, directory);
        if (name == "already enabled") camera.Current[0x10] = 1;
        if (name == "unknown generation") camera.Current[0x1FFF8] = 2;
        if (name == "wrong region") camera.Region[0] = 3;
        if (name == "wrong language") camera.Region[1] = 23;
        if (name == "backup") File.WriteAllText(directory, "blocked");
        string expected = name == "preflight" ? null : Writer.Sha256(camera.Current);
        if (name == "stale") camera.Current[45] = 1;
        bool ok = false;
        try
        {
            Writer.RunSession(camera, expected, directory);
            ok = true;
        }
        catch (InvalidDataException) { }
        catch (IOException) { }
        Check(ok == success && camera.Stages == stages && camera.Commits == commits &&
              camera.Enters == sessions && camera.Leaves == sessions, name);
        if (stages == 0) Check(!Directory.Exists(directory), name + ": unexpected backup");
        cases++;
    }

    public static int Main()
    {
        string hash = new string('a', 64);
        string[] write = { "--stock-c120", "--expected-sha256", hash, "--confirm",
                           "ENABLE_AND_COMMIT_ALL_LANGUAGE_MENU" };
        string result;
        Check(Writer.Parse(write, out result) && result == hash.ToUpperInvariant(), "write arguments");
        Check(Writer.Parse(new[] { "--preflight" }, out result) && result == null, "preflight");
        Check(!Writer.Parse(new string[0], out result), "empty arguments");
        for (int i = 0; i < write.Length; i++)
        {
            string[] wrong = (string[])write.Clone();
            wrong[i] = new string('x', 64);
            Check(!Writer.Parse(wrong, out result), "invalid argument " + i);
        }
        Check(Writer.Supported("Nikon Corporation", "Z 30", "V1.20"), "stock identity");
        Check(!Writer.Supported("Nikon Corporation", "Z 50", "V1.20"), "other model");
        Check(!Writer.Supported("Nikon Corporation", "Z 30", "V1.21"), "other version");
        string root = Path.Combine(Path.GetTempPath(), "z30-language-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        try
        {
            Case(root, "preflight", true, 0, 0, 1);
            foreach (string name in new[] { "stale", "already enabled", "unknown generation",
                       "wrong region", "wrong language", "inconsistent", "short", "backup" })
                Case(root, name, false, 0, 0, 1);
            foreach (string name in new[] { "busy", "flag", "extra", "counter", "unstable", "region changed" })
                Case(root, name, false, 1, 0, 1);
            Case(root, "commit", false, 1, 1, 1);
            Case(root, "leave", false, 1, 1, 1);
            Case(root, "readback", false, 1, 1, 2);
            Case(root, "region after commit", false, 1, 1, 2);
            Case(root, "flag only", true, 1, 1, 2);
            Case(root, "normal", true, 1, 1, 2);
        }
        finally { Directory.Delete(root, true); }
        Console.WriteLine("PASS: argument and identity checks, {0} simulated sessions. No USB access.", cases);
        return 0;
    }
}
