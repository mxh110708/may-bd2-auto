using Mono.Cecil;
using Mono.Cecil.Cil;
namespace BD2Territory.Compatibility;
public static class LayoutBindings
{
 public static Dictionary<string,MethodDefinition> Resolve(ResolvedBindings r)
 {
  var inventory=r.Types[r.Contract.Roles["Inventory"]];
  var tables=BindingResolver.Api(r,r.Contract.Apis.Single(a=>a.Role=="Tables.Building")).DeclaringType;
  var controller=r.Types["FieldEvent.Life.LifeChunkController"];
  bool Parameters(MethodDefinition m,params string[] types)=>m.Parameters.Select(p=>p.ParameterType.FullName).SequenceEqual(types);
  var crafting=tables.Methods.Single(m=>m.IsStatic&&m.ReturnType.FullName=="Proto.Design.common.LifeCraftingObjectTable"&&Parameters(m,"System.Int32"));
  var world=tables.Methods.Single(m=>m.IsStatic&&m.ReturnType.FullName=="Proto.Design.common.LifeWorldTable"&&Parameters(m,"System.Int32"));
  var worldIds=tables.Methods.Single(m=>m.IsStatic&&m.ReturnType.FullName=="System.Collections.Generic.List`1<System.Int32>"&&m.Parameters.Count==0&&m.HasBody&&m.Body.Instructions.Any(i=>i.OpCode.Code==Code.Ldstr&&Equals(i.Operand,"LifeWorldTable")));
  var prefabPath=tables.Methods.Single(m=>m.IsStatic&&m.ReturnType.FullName=="System.String"&&Parameters(m,"Proto.Net.Define_LifeObjectType","System.String"));
  var unplace=controller.Methods.Single(m=>!m.IsStatic&&m.ReturnType.FullName=="System.Void"&&Parameters(m,"FieldEvent.Life.Chunk.LifePlaceableObject","System.Action")&&m.HasBody&&m.Body.Instructions.Any(i=>i.Operand is MethodReference mr&&mr.DeclaringType.FullName==inventory.FullName&&mr.Resolve() is MethodDefinition md&&md.HasBody&&md.Body.Instructions.Any(j=>j.OpCode.Code==Code.Newobj&&j.Operand is MethodReference ctor&&ctor.DeclaringType.FullName=="Proto.Net.LifeWorldObjectUnplaceSaveRequest")));
  var housing=r.Types["AvatarLifeHousingEditUI"];
  var select=housing.Methods.Single(m=>!m.IsStatic&&m.ReturnType.FullName=="System.Void"&&Parameters(m,"FieldEvent.Life.Chunk.LifePlaceableObject")&&m.HasBody
   &&m.Body.Instructions.Any(i=>i.Operand is MethodReference mr&&mr.DeclaringType.FullName=="AvatarLifeHousingEditUI_EditUI"&&mr.Name=="SetSelectedLPO")
   &&!m.Body.Instructions.Any(i=>i.Operand is MethodReference mr&&(mr.Name=="StartCoroutine"||mr.Name=="SetTemporaryBuilding")));
  var craft=inventory.Methods.Single(m=>m.IsStatic&&m.ReturnType.FullName=="System.Void"&&Parameters(m,"System.Int32","System.Int32","System.Collections.Generic.List`1<Proto.Net.ItemDBInfo>","System.Action")&&m.HasBody&&m.Body.Instructions.Any(i=>i.OpCode.Code==Code.Newobj&&i.Operand is MethodReference ctor&&ctor.DeclaringType.FullName=="Proto.Net.LifeCraftingRequest"));
  return new(){["Tables.Crafting"]=crafting,["Tables.World"]=world,["Tables.WorldIds"]=worldIds,["Layout.PrefabPath"]=prefabPath,["Layout.Select"]=select,["Layout.Unplace"]=unplace,["Layout.Craft"]=craft};
 }
}
