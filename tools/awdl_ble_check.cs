// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// Passive over-the-air check for the Z30's 20 byte D17 wake payload.
// Reports only aggregate counts, never stores nearby device identifiers.
using System;
using System.Threading;
using Windows.Devices.Bluetooth.Advertisement;
using Windows.Storage.Streams;

public static class AwdlBleCheck {
    public static int Main(string[] args) {
        int seconds;
        if (args.Length != 1 || !int.TryParse(args[0], out seconds) || seconds < 1 || seconds > 60) return 2;
        var watcher = new BluetoothLEAdvertisementWatcher();
        watcher.ScanningMode = BluetoothLEScanningMode.Passive;
        int count = 0;
        watcher.Received += (sender, e) => {
            foreach (var m in e.Advertisement.ManufacturerData) {
                if (m.CompanyId != 0x004c || m.Data.Length != 20) continue;
                byte[] raw = new byte[20];
                using (var r = DataReader.FromBuffer(m.Data)) r.ReadBytes(raw);
                if (raw[0] != 5 || raw[1] != 18 || raw[10] != 1) continue;
                bool match = true;
                for (int i = 2; i != raw.Length; ++i) if (i != 10 && raw[i] != 0) match = false;
                if (match) Interlocked.Increment(ref count);
            }
        };
        watcher.Start();
        for (int i = 0; i < seconds; ++i) {
            Thread.Sleep(1000);
            Console.WriteLine("{0:O} {1} {2}", DateTime.UtcNow, watcher.Status, Interlocked.Exchange(ref count, 0));
            if (watcher.Status == BluetoothLEAdvertisementWatcherStatus.Aborted) return 1;
        }
        watcher.Stop();
        return 0;
    }
}
