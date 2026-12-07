using Mono.Cecil;
using Mono.Cecil.Cil;
namespace BD2Fishing.Compatibility;
public static class RecoveryBindings
{
    public static Dictionary<string, MethodDefinition> Resolve(ResolvedBindings r)
    {
        var inventory = r.Types[r.Contract.Roles["Inventory"]];
        var refresh = inventory.Methods.Single(m => m.IsStatic && m.ReturnType.FullName == "System.Void"
            && m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(new[] { "System.Boolean" })
            && m.HasBody && m.Body.Instructions.Any(i => i.OpCode.Code == Code.Newobj
                && i.Operand is MethodReference call && call.DeclaringType.FullName == "Proto.Net.FishingItemInfoRequest"));
        var network = refresh.Body.Instructions.Select(i => i.Operand).OfType<MethodReference>()
            .Where(m => m.ReturnType.FullName == "BDNetwork.NetworkManager" && m.Parameters.Count == 0)
            .Select(m => m.Resolve()).Distinct().Single();
        var manager=network.ReturnType.Resolve();
        bool Packet(TypeReference type){
            for(var next=type?.Resolve();next!=null;next=next.BaseType?.Resolve())
                if(next.Fields.Any(f=>!f.IsStatic&&f.FieldType.FullName=="Google.Protobuf.IMessage"))return true;
            return false;
        }
        var containers=manager.Fields.Where(f=>!f.IsStatic).Select(f=>f.FieldType).OfType<GenericInstanceType>().ToArray();
        if(containers.Count(t=>t.ElementType.FullName==typeof(Queue<>).FullName&&Packet(t.GenericArguments[0]))!=1
            ||containers.Count(t=>t.ElementType.FullName==typeof(Dictionary<,>).FullName&&t.GenericArguments[0].FullName=="System.String"&&Packet(t.GenericArguments[1]))!=1)
            throw new InvalidOperationException("Native network request containers are ambiguous; no injection.");
        return new() { ["Inventory.RefreshItems"] = refresh, ["Network.Instance"] = network };
    }

    public static Dictionary<string, IMemberDefinition> ResolveMapCatalog(ResolvedBindings r)
    {
        var tables = BindingResolver.Api(r, r.Contract.Apis.Single(a => a.Role == "Tables.Default")).DeclaringType;
        var mapGroup = tables.Methods.Single(m => m.IsStatic
            && m.ReturnType.FullName == "Proto.Design.common.FishingMapGroupTable"
            && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.FullName == "System.Int32");
        var cacheField = tables.Fields.Single(f => f.IsStatic
            && f.FieldType is GenericInstanceType gt && gt.GenericArguments.Count == 2
            && gt.GenericArguments[0].FullName == "System.Int32"
            && gt.GenericArguments[1].FullName == "Proto.Design.common.FishingMapGroupTable");
        var cacheType = cacheField.FieldType.Resolve();
        var keysField = cacheType.Fields.Single(f => !f.IsStatic
            && f.FieldType is GenericInstanceType gt
            && gt.ElementType.FullName == "System.Collections.Generic.List`1"
            && gt.GenericArguments.Count == 1 && gt.GenericArguments[0] is GenericParameter gp && gp.Position == 0);
        var manager = r.Types["gamfs.Fishing.FishingManager"];
        var singleton = manager.BaseType?.Resolve() ?? throw new InvalidOperationException("FishingManager singleton base is missing.");
        if (!singleton.Methods.Any(m => m.IsStatic && m.IsPublic && m.Name == "get_IsInstanceCreated" && m.Parameters.Count == 0 && m.ReturnType.FullName == "System.Boolean")
            || !singleton.Methods.Any(m => m.IsStatic && m.IsPublic && m.Name == "get_Instance" && m.Parameters.Count == 0))
            throw new InvalidOperationException("FishingManager singleton accessors changed; no injection.");
        return new()
        {
            ["Tables.MapGroup"] = mapGroup,
            ["Tables.MapGroupCache"] = cacheField,
            ["Tables.MapGroupKeys"] = keysField
        };
    }
}
