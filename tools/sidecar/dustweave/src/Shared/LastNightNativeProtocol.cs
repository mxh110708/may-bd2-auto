using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;

namespace Dustweave.LastNight.Native
{
    internal static class LastNightPackDatabase
    {
        // A database name in the cache is not evidence of a live SQLite handle:
        // cartridge changes may leave a closed entry behind. Querying that
        // handle raises the game's misleading "out of memory" error popup.
        internal static bool IsOpen(object manager, int pack)
        {
            if (manager == null || pack <= 0) return false;
            var lookup = manager.GetType().GetMethods(BindingFlags.Public | BindingFlags.Instance)
                .Single(m => m.Name == "GetSQLite" && m.ReturnType == typeof(bool) && m.GetParameters().Length == 2 &&
                    m.GetParameters()[0].ParameterType == typeof(string) && m.GetParameters()[1].IsOut);
            var args = new object[] { "pack" + pack, null };
            if (!(bool)lookup.Invoke(manager, args) || args[1] == null) return false;
            var state = args[1].GetType().GetProperties(BindingFlags.Public | BindingFlags.Instance)
                .Single(p => p.PropertyType.FullName == "System.Data.ConnectionState" && p.GetIndexParameters().Length == 0 && p.CanRead);
            return string.Equals(state.GetValue(args[1], null).ToString(), "Open", StringComparison.Ordinal);
        }
    }

    // Shared by the offline binding checks and the game-side adapter. Resolve
    // protocol roles from constructors, signatures and direct member references;
    // neither obfuscated names nor a global client version are compatibility gates.
    internal sealed class LastNightNativeProtocol
    {
        readonly Type readRequest;
        readonly PropertyInfo sequence;
        readonly MethodInfo sequenceReader, networkReader, send;
        internal readonly MethodInfo CombinedSave;
        internal readonly MethodInfo ChangeMainOption;

        internal bool NetworkIdle
        {
            get
            {
                object network = networkReader.Invoke(null, null);
                if (network == null) return false;
                // Current public accessor names survive property metadata
                // renaming. Validate signatures, not the renamed property names.
                var busy = network.GetType().GetMethod("get_IsRequesting", BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
                var batches = network.GetType().GetMethod("get_BatchCount", BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
                if (busy == null || busy.ReturnType != typeof(bool) || batches == null || batches.ReturnType != typeof(int))
                    throw new InvalidOperationException("lastnight.network_state_unavailable");
                return !(bool)busy.Invoke(network, null) && (int)batches.Invoke(network, null) == 0;
            }
        }

        internal LastNightNativeProtocol(IEnumerable<Type> clientTypes, Type readRequest,
            Type saveRequest, Type deckRow, Type equipmentRow,
            Type changeMainOptionRequest = null, Type equipRow = null)
        {
            this.readRequest = readRequest;
            var methods = clientTypes.SelectMany(t => t.GetMethods(BindingFlags.Static |
                BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly)).ToArray();
            var read = Unique(methods.Where(m => m.ReturnType == typeof(void) &&
                Args(m, typeof(Action), typeof(bool)) && Constructs(m, readRequest)), "read");
            CombinedSave = Unique(methods.Where(m => m.ReturnType == typeof(void) &&
                Args(m, typeof(List<>).MakeGenericType(deckRow), typeof(Action),
                    typeof(List<>).MakeGenericType(equipmentRow)) && Constructs(m, saveRequest)), "combined_save");
            if (read.DeclaringType != CombinedSave.DeclaringType)
                throw new InvalidOperationException("lastnight.native_role_owner_mismatch");
            if (changeMainOptionRequest != null && equipRow != null)
            {
                ChangeMainOption = Unique(methods.Where(m => m.ReturnType == typeof(void) &&
                    Args(m, typeof(int), typeof(int), equipRow, typeof(Action)) &&
                    Constructs(m, changeMainOptionRequest)), "change_main_option");
            }
            sequence = readRequest.GetProperty("Seq");
            if (sequence == null || !sequence.CanWrite || sequence.PropertyType != typeof(int))
                throw new InvalidOperationException("lastnight.native_sequence_unavailable");
            var calls = Members(read).OfType<MethodInfo>().Distinct().ToArray();
            sequenceReader = Unique(calls.Where(m => m.IsStatic && m.ReturnType == sequence.PropertyType && Args(m)), "sequence");
            send = Unique(calls.Where(m => !m.IsStatic && m.ReturnType == typeof(void) && IsByteSend(m, readRequest)), "send");
            networkReader = Unique(calls.Where(m => m.IsStatic && m.ReturnType == send.DeclaringType && Args(m)), "network");
        }

        // The stock read wrapper initializes and SAVES a default deck when the
        // server returns empty. Deliberately never invoke that wrapper or its
        // response handler. A confirmed empty response is valid inspection data.
        // The caller supplies its current host lease/account/deadline guard.
        internal void Read(Func<bool> ownsSession, Func<byte[], int, int, bool> receive)
        {
            if (!ownsSession()) throw new InvalidOperationException("lastnight.session_changed");
            var request = Activator.CreateInstance(readRequest);
            sequence.SetValue(request, sequenceReader.Invoke(null, null), null);
            var parameters = send.GetParameters();
            Func<byte[], int, int, bool> guarded = (bytes, code, error) => ownsSession() && receive(bytes, code, error);
            var callback = Delegate.CreateDelegate(parameters[1].ParameterType, guarded.Target, guarded.Method);
            var args = new object[parameters.Length];
            args[0] = request; args[1] = callback;
            for (int i = 2; i < args.Length; i++) args[i] = parameters[i].DefaultValue;
            var network = networkReader.Invoke(null, null);
            if (network == null) throw new InvalidOperationException("lastnight.network_unavailable");
            if (!ownsSession()) throw new InvalidOperationException("lastnight.session_changed");
            send.Invoke(network, args);
        }

        static bool IsByteSend(MethodInfo method, Type request)
        {
            var args = method.GetParameters();
            if (args.Length < 2 || !args[0].ParameterType.IsAssignableFrom(request) ||
                !typeof(Delegate).IsAssignableFrom(args[1].ParameterType) || args.Skip(2).Any(p => !p.IsOptional)) return false;
            var invoke = args[1].ParameterType.GetMethod("Invoke");
            return invoke != null && invoke.ReturnType == typeof(bool) && Args(invoke, typeof(byte[]), typeof(int), typeof(int));
        }

        internal static bool Args(MethodBase method, params Type[] types)
        { return method.GetParameters().Select(p => p.ParameterType).SequenceEqual(types); }

        static bool Constructs(MethodInfo method, Type type)
        { return Members(method).OfType<ConstructorInfo>().Any(c => c.DeclaringType == type && c.GetParameters().Length == 0); }

        static MethodInfo Unique(IEnumerable<MethodInfo> candidates, string role)
        {
            var values = candidates.Distinct().Take(2).ToArray();
            if (values.Length != 1) throw new InvalidOperationException("lastnight.native_role_" + role + "_ambiguous");
            return values[0];
        }

        static readonly Dictionary<short, OpCode> Codes = typeof(OpCodes).GetFields(BindingFlags.Static | BindingFlags.Public)
            .Where(f => f.FieldType == typeof(OpCode)).Select(f => (OpCode)f.GetValue(null)).ToDictionary(c => c.Value);

        internal static IEnumerable<MemberInfo> Members(MethodInfo method)
        {
            var body = method.GetMethodBody();
            if (body == null) yield break;
            byte[] bytes = body.GetILAsByteArray();
            for (int p = 0; p < bytes.Length;)
            {
                short code = bytes[p++];
                if (code == 254) code = (short)(0xfe00 | bytes[p++]);
                var kind = Codes[code].OperandType;
                int size = kind == OperandType.InlineNone ? 0 : kind == OperandType.ShortInlineBrTarget ||
                    kind == OperandType.ShortInlineI || kind == OperandType.ShortInlineVar ? 1 :
                    kind == OperandType.InlineVar ? 2 : kind == OperandType.InlineI8 || kind == OperandType.InlineR ? 8 :
                    kind == OperandType.InlineSwitch ? 4 + 4 * BitConverter.ToInt32(bytes, p) : 4;
                if (kind == OperandType.InlineMethod || kind == OperandType.InlineField)
                    yield return method.Module.ResolveMember(BitConverter.ToInt32(bytes, p),
                        method.DeclaringType.GetGenericArguments(), method.GetGenericArguments());
                p += size;
            }
        }
    }
}
