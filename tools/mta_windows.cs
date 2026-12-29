// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
//
// Bluetooth LE and Wi-Fi Direct helper of mta_send.py, which compiles it with the C# compiler of Windows.
//   scan <seconds>          DATA <address> <random 0/1> <signal> <section type, hex> <section, hex>
//   group <name> <password> GROUP <IPv4> <address of the adapter>, then JOIN <id> for every device;
//                           the network stays open until standard input closes
//   talk <address> <random> STATUS <hex>; then takes one line of hex, writes it to the phone, WRITTEN
//   NOTE <text>, ERROR <text>
using System;
using System.Collections.Generic;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Threading;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.Advertisement;
using Windows.Devices.Bluetooth.GenericAttributeProfile;
using Windows.Devices.WiFiDirect;
using Windows.Foundation;
using Windows.Storage.Streams;

public static class MtaWindows {
    static Guid Short(string id) { return new Guid("0000" + id + "-0000-1000-8000-00805f9b34fb"); }

    static void Say(string format, params object[] values) {
        lock (typeof(MtaWindows)) {
            Console.WriteLine(string.Format(format, values).Replace("\r", " ").Replace("\n", " "));
            Console.Out.Flush();
        }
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

    static int Scan(int seconds) {
        var seen = new HashSet<string>();
        var watcher = new BluetoothLEAdvertisementWatcher();
        watcher.ScanningMode = BluetoothLEScanningMode.Active;
        watcher.Received += (sender, e) => {
            foreach (var part in e.Advertisement.DataSections) {
                if (part.DataType != 0x16 && part.DataType != 0x06 && part.DataType != 0x07) continue;
                string hex = Hex(part.Data);
                lock (seen) if (!seen.Add(e.BluetoothAddress + " " + part.DataType + hex)) continue;
                Say("DATA {0:X12} {1} {2} {3:X2} {4}", e.BluetoothAddress,
                    e.BluetoothAddressType == BluetoothAddressType.Random ? 1 : 0, e.RawSignalStrengthInDBm,
                    part.DataType, hex);
            }
        };
        watcher.Start();
        Thread.Sleep(seconds * 1000);
        bool failed = watcher.Status == BluetoothLEAdvertisementWatcherStatus.Aborted;
        watcher.Stop();
        if (failed) Say("ERROR Bluetooth LE search failed. Is Bluetooth on?");
        return failed ? 1 : 0;
    }

    // The virtual adapter that got an address when the group started.
    static bool Announce() {
        foreach (var card in NetworkInterface.GetAllNetworkInterfaces()) {
            if (!card.Description.Contains("Wi-Fi Direct Virtual Adapter")) continue;
            if (card.OperationalStatus != OperationalStatus.Up) continue;
            foreach (var one in card.GetIPProperties().UnicastAddresses) {
                if (one.Address.AddressFamily != AddressFamily.InterNetwork) continue;
                if (one.Address.ToString().StartsWith("169.254.")) continue;
                Say("GROUP {0} {1}", one.Address, card.GetPhysicalAddress());
                return true;
            }
        }
        return false;
    }

    static int Group(string name, string password) {
        var joined = new List<WiFiDirectDevice>();
        var listener = new WiFiDirectConnectionListener();
        listener.ConnectionRequested += (sender, e) => {
            var request = e.GetConnectionRequest();
            string id = request.DeviceInformation.Id;
            Say("JOIN {0}", id);
            new Thread(() => {
                try {
                    var device = Wait(WiFiDirectDevice.FromIdAsync(id), 30);
                    lock (joined) joined.Add(device);
                    device.ConnectionStatusChanged += (d, x) => Say("NOTE {0}: {1}", id, d.ConnectionStatus);
                    foreach (var pair in device.GetConnectionEndpointPairs())
                        Say("NOTE {0} has {1}", id, pair.RemoteHostName);
                } catch (Exception error) {
                    Say("NOTE {0}: {1}", id, error.Message);
                }
            }) { IsBackground = true }.Start();
        };
        var publisher = new WiFiDirectAdvertisementPublisher();
        publisher.Advertisement.IsAutonomousGroupOwnerEnabled = true;
        publisher.Advertisement.ListenStateDiscoverability = WiFiDirectAdvertisementListenStateDiscoverability.Normal;
        publisher.Advertisement.LegacySettings.IsEnabled = true;
        publisher.Advertisement.LegacySettings.Ssid = name;
        publisher.Advertisement.LegacySettings.Passphrase.Password = password;
        publisher.StatusChanged += (sender, e) => Say("NOTE Wi-Fi Direct: {0} {1}", e.Status, e.Error);
        publisher.Start();
        bool known = false;
        for (int i = 0; i < 75 && !known; ++i) {
            if (publisher.Status == WiFiDirectAdvertisementPublisherStatus.Aborted) break;
            Thread.Sleep(200);
            known = Announce();
        }
        if (known) while (Console.ReadLine() != null) { }
        else Say("ERROR Windows did not open the Wi-Fi Direct network");
        publisher.Stop();
        lock (joined) foreach (var device in joined) device.Dispose();
        return known ? 0 : 1;
    }

    static GattCharacteristic Find(GattDeviceService service, string id) {
        var found = Wait(service.GetCharacteristicsForUuidAsync(Short(id), BluetoothCacheMode.Uncached), 10);
        if (found.Status != GattCommunicationStatus.Success || found.Characteristics.Count == 0)
            throw new Exception("characteristic " + id + " not found: " + found.Status);
        return found.Characteristics[0];
    }

    static int Talk(ulong address, bool random) {
        var type = random ? BluetoothAddressType.Random : BluetoothAddressType.Public;
        using (var device = Wait(BluetoothLEDevice.FromBluetoothAddressAsync(address, type), 10)) {
            if (device == null) throw new Exception("the phone is gone");
            var services = Wait(device.GetGattServicesForUuidAsync(Short("9955"), BluetoothCacheMode.Uncached), 15);
            if (services.Status != GattCommunicationStatus.Success || services.Services.Count == 0)
                throw new Exception("service 9955 not found: " + services.Status);
            using (var service = services.Services[0]) {
                Say("NOTE largest packet {0}", service.Session.MaxPduSize);
                var value = Wait(Find(service, "9954").ReadValueAsync(BluetoothCacheMode.Uncached), 10);
                if (value.Status != GattCommunicationStatus.Success) throw new Exception("read: " + value.Status);
                var target = Find(service, "9953");
                Say("STATUS {0}", Hex(value.Value));
                string line = Console.ReadLine();
                if (string.IsNullOrEmpty(line)) return 1;
                var bytes = new byte[line.Length / 2];
                for (int i = 0; i < bytes.Length; ++i) bytes[i] = Convert.ToByte(line.Substring(2 * i, 2), 16);
                var writer = new DataWriter();
                writer.WriteBytes(bytes);
                var done = Wait(target.WriteValueWithResultAsync(writer.DetachBuffer(), GattWriteOption.WriteWithResponse), 15);
                if (done.Status != GattCommunicationStatus.Success)
                    throw new Exception("write: " + done.Status + " " + done.ProtocolError);
                Say("WRITTEN");
            }
        }
        return 0;
    }

    public static int Main(string[] args) {
        try {
            if (args[0] == "scan") return Scan(int.Parse(args[1]));
            if (args[0] == "group") return Group(args[1], args[2]);
            if (args[0] == "talk") return Talk(Convert.ToUInt64(args[1], 16), args[2] == "1");
            Say("ERROR unknown command");
        } catch (Exception error) {
            Say("ERROR {0}", error.Message);
        }
        return 1;
    }
}
