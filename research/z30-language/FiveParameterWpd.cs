// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
using System;
using System.Reflection;
using PortableDeviceLib;
using ApiParamCollection = PortableDeviceApiLib.IPortableDevicePropVariantCollection;
using ApiPortableDeviceClass = PortableDeviceApiLib.PortableDeviceClass;
using ApiPropVariant = PortableDeviceApiLib.tag_inner_PROPVARIANT;
using ApiValues = PortableDeviceApiLib.IPortableDeviceValues;
using ParamCollectionClass = PortableDeviceTypesLib.PortableDevicePropVariantCollectionClass;
using ValuesClass = PortableDeviceTypesLib.PortableDeviceValuesClass;

// This camera expects all five parameters, including unused zeros.
// Keep the transport used by the original x86 Windows tool.
internal static class FiveParameterWpd
{
    private const BindingFlags AllMembers =
        BindingFlags.Public | BindingFlags.NonPublic |
        BindingFlags.Instance | BindingFlags.Static;

    private static PortableDeviceApiLib._tagpropertykey Key(string name)
    {
        FieldInfo field = typeof(PortableDevicePKeys).GetField(name, AllMembers);
        if (field == null) throw new MissingFieldException(typeof(PortableDevicePKeys).FullName, name);
        return (PortableDeviceApiLib._tagpropertykey)field.GetValue(null);
    }

    private static ApiValues NewValues()
    {
        return (ApiValues)(object)new ValuesClass();
    }

    private static ApiPortableDeviceClass NativeDevice(StillImageDevice imageDevice)
    {
        FieldInfo field = typeof(StillImageDevice).GetField("portableDeviceClass", AllMembers);
        if (field == null)
            throw new MissingFieldException(typeof(StillImageDevice).FullName, "portableDeviceClass");
        return (ApiPortableDeviceClass)field.GetValue(imageDevice);
    }

    private static ApiParamCollection FiveParameters(
        StillImageDevice imageDevice,
        uint p1, uint p2, uint p3, uint p4, uint p5)
    {
        ApiParamCollection collection =
            (ApiParamCollection)(object)new ParamCollectionClass();
        MethodInfo converter = typeof(StillImageDevice).GetMethod(
            "UintToPropVariant", AllMembers, null,
            new Type[] { typeof(uint), typeof(ApiPropVariant).MakeByRefType() }, null);
        if (converter == null)
            throw new MissingMethodException(typeof(StillImageDevice).FullName, "UintToPropVariant");

        foreach (uint value in new uint[] { p1, p2, p3, p4, p5 })
        {
            ApiPropVariant variant = new ApiPropVariant();
            object[] arguments = new object[] { value, variant };
            converter.Invoke(imageDevice, arguments);
            variant = (ApiPropVariant)arguments[1];
            collection.Add(ref variant);
        }
        return collection;
    }

    private static void SetCommand(ApiValues values, string commandName)
    {
        PortableDeviceApiLib._tagpropertykey command = Key(commandName);
        PortableDeviceApiLib._tagpropertykey key =
            Key("WPD_PROPERTY_COMMON_COMMAND_CATEGORY");
        Guid category = command.fmtid;
        values.SetGuidValue(ref key, ref category);
        key = Key("WPD_PROPERTY_COMMON_COMMAND_ID");
        values.SetUnsignedIntegerValue(ref key, command.pid);
    }

    private static uint HResult(ApiValues values)
    {
        PortableDeviceApiLib._tagpropertykey key =
            Key("WPD_PROPERTY_COMMON_HRESULT");
        int result;
        values.GetErrorValue(ref key, out result);
        return unchecked((uint)result);
    }

    public static uint ExecuteNoData(
        StillImageDevice imageDevice, int operation,
        uint p1, uint p2, uint p3, uint p4, uint p5)
    {
        ApiValues request = NewValues();
        ApiParamCollection parameters = FiveParameters(imageDevice, p1, p2, p3, p4, p5);
        SetCommand(request, "WPD_COMMAND_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE");

        PortableDeviceApiLib._tagpropertykey key =
            Key("WPD_PROPERTY_MTP_EXT_OPERATION_CODE");
        request.SetUnsignedIntegerValue(ref key, unchecked((uint)operation));
        key = Key("WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS");
        request.SetIPortableDevicePropVariantCollectionValue(ref key, parameters);

        ApiValues response;
        NativeDevice(imageDevice).SendCommand(0, request, out response);
        uint result = HResult(response);
        if (result != 0) return result;
        key = Key("WPD_PROPERTY_MTP_EXT_RESPONSE_CODE");
        response.GetUnsignedIntegerValue(ref key, out result);
        return result;
    }

    public static MTPDataResponse ExecuteReadData(
        StillImageDevice imageDevice, int operation,
        uint p1, uint p2, uint p3, uint p4, uint p5)
    {
        ApiParamCollection parameters = FiveParameters(imageDevice, p1, p2, p3, p4, p5);
        MethodInfo reader = typeof(StillImageDevice).GetMethod(
            "ExecuteReadData", AllMembers, null,
            new Type[] { typeof(int), typeof(ApiParamCollection) }, null);
        if (reader == null)
            throw new MissingMethodException(typeof(StillImageDevice).FullName, "ExecuteReadData");
        try
        {
            return (MTPDataResponse)reader.Invoke(
                imageDevice, new object[] { operation, parameters });
        }
        catch (TargetInvocationException exception)
        {
            if (exception.InnerException != null) throw exception.InnerException;
            throw;
        }
    }

    public static uint StageLanguage(StillImageDevice imageDevice)
    {
        const int operation = 0x94FE;
        byte[] data = { 1 };
        ApiParamCollection parameters = FiveParameters(imageDevice, 0xF02E, 0x10, 1, 0, 0);
        ApiPortableDeviceClass native = NativeDevice(imageDevice);
        ApiValues request = NewValues();
        ApiValues transfer = NewValues();
        ApiValues response;

        SetCommand(request, "WPD_COMMAND_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_WRITE");
        PortableDeviceApiLib._tagpropertykey key =
            Key("WPD_PROPERTY_MTP_EXT_TRANSFER_DATA");
        request.SetBufferValue(ref key, ref data[0], unchecked((uint)data.Length));
        key = Key("WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS");
        request.SetIPortableDevicePropVariantCollectionValue(ref key, parameters);
        key = Key("WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE");
        request.SetUnsignedLargeIntegerValue(ref key, unchecked((ulong)data.Length));
        key = Key("WPD_PROPERTY_MTP_EXT_OPERATION_CODE");
        request.SetUnsignedIntegerValue(ref key, unchecked((uint)operation));

        native.SendCommand(0, request, out response);
        uint result = HResult(response);
        if (result != 0) return result;
        string context;
        key = Key("WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT");
        response.GetStringValue(ref key, out context);

        transfer.Clear();
        response.Clear();
        SetCommand(transfer, "WPD_COMMAND_MTP_EXT_WRITE_DATA");
        key = Key("WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT");
        transfer.SetStringValue(ref key, context);
        key = Key("WPD_PROPERTY_MTP_EXT_TRANSFER_DATA");
        transfer.SetBufferValue(ref key, ref data[0], unchecked((uint)data.Length));
        key = Key("WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_WRITE");
        transfer.SetUnsignedIntegerValue(ref key, unchecked((uint)data.Length));
        key = Key("WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS");
        transfer.SetIPortableDevicePropVariantCollectionValue(ref key, parameters);
        native.SendCommand(0, transfer, out response);
        result = HResult(response);
        if (result != 0) return result;

        transfer.Clear();
        response.Clear();
        SetCommand(transfer, "WPD_COMMAND_MTP_EXT_END_DATA_TRANSFER");
        key = Key("WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT");
        transfer.SetStringValue(ref key, context);
        native.SendCommand(0, transfer, out response);
        result = HResult(response);
        if (result != 0) return result;
        key = Key("WPD_PROPERTY_MTP_EXT_RESPONSE_CODE");
        response.GetUnsignedIntegerValue(ref key, out result);
        return result;
    }
}
