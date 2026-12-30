// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
//
// Bluetooth LE helper of quickshare_send.py, which compiles it with the C# compiler of Windows.
// Prints what nearby phones say about Quick Share:
//   ADV  <address> <signal> <service data of FEF3, hex>
//   GATT <address> <slot> <advertisement stored in that slot, hex>
//   NOTE <text>
// Meanwhile it advertises as a Quick Share sender, which makes phones show themselves.
// Only the public Quick Share advertisement is read; nothing is written and nothing is paired.
using System;
using System.Collections.Generic;
using System.Threading;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.Advertisement;
using Windows.Devices.Bluetooth.GenericAttributeProfile;
using Windows.Foundation;
using Windows.Storage.Streams;

public static class QuickShareBle {
    static readonly Guid Service = new Guid("0000fef3-0000-1000-8000-00805f9b34fb");

    // FE2C service data of a sender, as rquickshare (blea.rs) sends it.
    static readonly byte[] Sender = { 0x2C, 0xFE, 252, 18, 142, 1, 66, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                      191, 45, 91, 160, 225, 216, 117, 36, 202, 0 };

    static BluetoothLEAdvertisementPublisher Advertise() {
        var writer = new DataWriter();
        writer.WriteBytes(Sender);
        var publisher = new BluetoothLEAdvertisementPublisher();
        publisher.Advertisement.DataSections.Add(new BluetoothLEAdvertisementDataSection(0x16, writer.DetachBuffer()));
        publisher.StatusChanged += (sender, e) => Console.WriteLine("NOTE sender advert: {0} {1}", e.Status, e.Error);
        publisher.Start();
        return publisher;
    }

    static T Wait<T>(IAsyncOperation<T> work, int seconds) {
        for (int i = 0; work.Status == AsyncStatus.Started; ++i) {
            if (i >= seconds * 20) { work.Cancel(); throw new Exception("no answer in time"); }
            Thread.Sleep(50);
        }
        return work.GetResults();
    }

    static string Hex(IBuffer data) {
        var bytes = new byte[data.Length];
        if (bytes.Length > 0) DataReader.FromBuffer(data).ReadBytes(bytes);
        return BitConverter.ToString(bytes).Replace("-", "");
    }

    static void Read(ulong address, BluetoothAddressType type) {
        using (var device = Wait(BluetoothLEDevice.FromBluetoothAddressAsync(address, type), 5)) {
            if (device == null) throw new Exception("device gone");
            var services = Wait(device.GetGattServicesForUuidAsync(Service, BluetoothCacheMode.Uncached), 10);
            if (services.Status != GattCommunicationStatus.Success) throw new Exception("services: " + services.Status);
            int slots = 0;
            foreach (var service in services.Services) {
                using (service) {
                    var found = Wait(service.GetCharacteristicsAsync(BluetoothCacheMode.Uncached), 10);
                    foreach (var item in found.Characteristics) {
                        string id = item.Uuid.ToString();
                        if (!id.StartsWith("00000000-0000-3000-8000-0000000000")) continue;
                        ++slots;
                        var value = Wait(item.ReadValueAsync(BluetoothCacheMode.Uncached), 10);
                        if (value.Status == GattCommunicationStatus.Success)
                            Console.WriteLine("GATT {0:X12} {1} {2}", address, id.Substring(34), Hex(value.Value));
                        else
                            Console.WriteLine("NOTE slot {0}: {1}", id.Substring(34), value.Status);
                    }
                }
            }
            if (slots == 0) throw new Exception("connected, but nothing is stored there");
        }
    }

    public static int Main(string[] args) {
        var seen = new HashSet<string>();
        var connect = new Dictionary<ulong, BluetoothAddressType>();
        var watcher = new BluetoothLEAdvertisementWatcher();
        watcher.ScanningMode = BluetoothLEScanningMode.Active;
        watcher.AllowExtendedAdvertisements = true;
        watcher.Received += (sender, e) => {
            foreach (var part in e.Advertisement.DataSections) {
                if (part.DataType != 0x16) continue;
                string hex = Hex(part.Data);
                if (!hex.StartsWith("F3FE")) continue;
                lock (seen) {
                    if (seen.Add(e.BluetoothAddress + hex))
                        Console.WriteLine("ADV {0:X12} {1} {2}", e.BluetoothAddress, e.RawSignalStrengthInDBm, hex.Substring(4));
                    // 17 bytes in Base64: a summary, the advertisement itself is stored on the phone.
                    if (e.IsConnectable || hex.Length == 4 + 46 && hex[4] == '5')
                        connect[e.BluetoothAddress] = e.BluetoothAddressType;
                }
            }
        };
        BluetoothLEAdvertisementPublisher publisher = null;
        try {
            publisher = Advertise();
        } catch (Exception error) {
            Console.WriteLine("NOTE sender advert: " + error.Message.Replace("\r", " ").Replace("\n", " "));
        }
        watcher.Start();
        Thread.Sleep(int.Parse(args[0]) * 1000);
        watcher.Stop();
        if (watcher.Status == BluetoothLEAdvertisementWatcherStatus.Aborted) {
            Console.WriteLine("NOTE Bluetooth LE search failed. Is Bluetooth on?");
            return 1;
        }
        Thread.Sleep(200);
        foreach (var one in connect) {
            try {
                Read(one.Key, one.Value);
            } catch (Exception error) {
                Console.WriteLine("NOTE {0:X12} {1}", one.Key, error.Message.Replace("\r", " ").Replace("\n", " "));
            }
        }
        if (publisher != null) publisher.Stop();
        return 0;
    }
}
