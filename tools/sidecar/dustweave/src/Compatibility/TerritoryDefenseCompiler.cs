using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace Dustweave.Compatibility;

/// <summary>Resolve the installed client's Life.LifeAction contracts semantically without shipping client symbol maps.</summary>
public static class TerritoryDefenseCompiler
{
    public static string Fingerprint => MetadataIndex.Hash("territory-defense-public-v29|" + typeof(TerritoryDefenseCompiler).Module.ModuleVersionId);

    public static byte[] Prepare(string managed)
    {
        using var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(managed);
        using var module = ModuleDefinition.ReadModule(Path.Combine(managed, "Assembly-CSharp.dll"), new ReaderParameters { AssemblyResolver = resolver });

        var names = new Dictionary<string, string>();
        TypeDefinition T(string name) => module.Types.Single(t => t.FullName == name);
        MethodDefinition M(TypeDefinition t, string name) => t.Methods.Single(m => m.Name == name);
        IEnumerable<MethodReference> Calls(MethodDefinition m) => m.Body.Instructions.Select(i => i.Operand).OfType<MethodReference>();
        void TypeName(string key, TypeReference t) => names.Add(key, t.FullName.Replace('/', '+'));
        void Method(string key, MethodReference m) => names.Add(key, m.DeclaringType.FullName.Replace('/', '+') + "|" + m.Name + "|" + m.Parameters.Count);
        void MethodSig(string key, MethodReference m) => names.Add(key, m.DeclaringType.FullName.Replace('/', '+') + "|" + m.Name + "|" + m.Parameters.Count + "|" + string.Join(",", m.Parameters.Select(p => p.ParameterType.Name)));
        void Field(string key, FieldReference f) => names.Add(key, f.Name);

        // 1. UIManager TopUI & UIBase animation controller
        var pad = T("Life.LifeAction.LifeActionGamePadController");
        Method("uiTop", Calls(M(pad, "OnClickA")).Single(c => !c.HasThis && c.Parameters.Count == 0 && c.ReturnType.Name == "UIBase"));
        Field("uiAnimation", M(T("UIBase"), "get_IsPlayingAnimation").Body.Instructions.Select(i => i.Operand).OfType<FieldReference>().Single());

        // 2. DataMgr static properties & helpers
        var dataMgr = module.Types.Single(t => t.Properties.Any(p => p.GetMethod?.IsStatic == true && p.PropertyType.Name == "LifeActionCurrentStatusInfo"));
        Method("dataCurrentStatus", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType.Name == "LifeActionCurrentStatusInfo"));
        Method("dataMgmtStatus", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType.Name == "LifeActionManagementStatusInfo"));
        Method("dataBattleInfo", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType.Name == "LifeActionBattleInfo"));
        Method("dataArtifacts", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].Name == "LifeActionManagementArtifactInfo"));
        var lootProp = dataMgr.Properties.Single(p => p.GetMethod?.IsStatic == true && p.SetMethod != null && p.PropertyType.Resolve()?.IsEnum == true);
        var lootEnum = lootProp.PropertyType.Resolve();
        foreach (var (ename, eval) in new[] { ("All", 0), ("Over1", 1), ("Over2", 2) })
            if (Convert.ToInt32(lootEnum.Fields.Single(f => f.Name == ename).Constant) != eval)
                throw new InvalidOperationException("TerritoryDefense LootingType enum meanings changed");
        Method("dataGetLooting", lootProp.GetMethod);
        Method("dataSetLooting", lootProp.SetMethod);
        Method("dataStageLocked", dataMgr.Methods.Single(m => m.IsStatic && m.ReturnType.Name == "Boolean" && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "LifeActionStageTable"));
        Method("dataStageInfo", dataMgr.Methods.Single(m => m.IsStatic && m.ReturnType.Name == "LifeActionStageInfo" && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32"));
        Method("dataGetCharMgmt", dataMgr.Methods.Single(m => m.IsStatic && m.ReturnType.Name == "LifeActionCharacterManagementInfo" && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32"));
        Method("dataUpgradeSkill", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 3 && m.Parameters[0].ParameterType.Name == "Int32" && m.Parameters[1].ParameterType.Name == "Int32" && m.Parameters[2].ParameterType is GenericInstanceType g && g.GenericArguments[0].Name == "LifeActionSkillUpgradeResponse"));
        Method("dataEquipArtifact", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 3 && m.Parameters[0].ParameterType.Name == "Int64" && m.Parameters[1].ParameterType.Name == "Int32" && m.Parameters[2].ParameterType is GenericInstanceType g && g.GenericArguments[0].Name == "LifeActionArtifactEquipResponse"));
        Method("dataUnequipArtifact", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 2 && m.Parameters[0].ParameterType.Name == "Int64" && m.Parameters[1].ParameterType is GenericInstanceType g && g.GenericArguments[0].Name == "LifeActionArtifactUnequipResponse"));
        Method("dataUpgradeArtifact", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 3 && m.Parameters[0].ParameterType.Name == "Int64" && m.Parameters[1].ParameterType.Name == "Int32" && m.Parameters[2].ParameterType is GenericInstanceType g && g.GenericArguments[0].Name == "LifeActionArtifactUpgradeResponse"));
        Method("dataSplitArtifacts", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 2 && m.Parameters[0].ParameterType is GenericInstanceType g0 && g0.ElementType.Name == "IEnumerable`1" && g0.GenericArguments[0].Name == "Int64" && m.Parameters[1].ParameterType is GenericInstanceType g1 && g1.GenericArguments[0].Name == "LifeActionArtifactSplitResponse"));
        Method("dataCombineArtifacts", dataMgr.Methods.Single(m => m.IsStatic && m.Parameters.Count == 2 && m.Parameters[0].ParameterType is GenericInstanceType g0 && g0.ElementType.Name == "IEnumerable`1" && g0.GenericArguments[0].Name == "Int64" && m.Parameters[1].ParameterType is GenericInstanceType g1 && g1.GenericArguments[0].Name == "LifeActionArtifactCombineResponse"));

        // 3. TableHelper static lookups
        var tableHelper = module.Types.Single(t => t.Methods.Any(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType.Name == "LifeActionDefaultTable"));
        Method("tableDefault", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType.Name == "LifeActionDefaultTable"));
        Method("tableStages", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 0 && m.ReturnType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].Name == "LifeActionStageTable"));
        Method("tableArtifact", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32" && m.ReturnType.Name == "LifeActionArtifactTable"));
        Method("tableArtifactSet", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32" && m.ReturnType.Name == "LifeActionArtifactSetTable"));
        Method("tableRewardPreview", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32" && m.ReturnType.Name == "LifeActionRewardPreviewTable"));
        Method("tableArtifactGrowth", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 2 && m.Parameters[0].ParameterType.Name == "Int32" && m.Parameters[1].ParameterType.Name == "Int32" && m.ReturnType.Name == "LifeActionArtifactGrowthTable"));
        Method("tableArtifactCombine", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType is GenericInstanceType g && g.ElementType.Name == "IList`1" && g.GenericArguments[0].Name == "LifeActionManagementArtifactInfo" && m.ReturnType.Name == "LifeActionArtifactCombineTable"));
        Method("tableCharSkillGroup", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32" && m.ReturnType.Name == "LifeActionCharSkillGroupTable"));
        Method("tableSkillList", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32" && m.ReturnType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionSkillTable"));
        Method("tableRangeSkillList", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Int32" && m.ReturnType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionRangeSkillTable"));
        Method("tableSkill", tableHelper.Methods.Single(m => m.IsStatic && m.Parameters.Count == 2 && m.Parameters[0].ParameterType.Name == "Int32" && m.Parameters[1].ParameterType.Name == "Int32" && m.ReturnType.Name == "LifeActionSkillTable"));

        // 3b. Artifact upgrade material & currency inventory lookups (extracted from AvatarActionArtifactUpgradeUI)
        var upgradeUi = T("Life.LifeAction.AvatarActionArtifactUpgradeUI");
        var stockHelper = upgradeUi.Methods.Single(m => m.HasBody && m.ReturnType.Name == "Int32" && m.Parameters.Count == 2 && m.Parameters[0].ParameterType.Name == "Int32" && m.Parameters[1].ParameterType.Name == "Int32");
        MethodSig("lifeObjectItem", Calls(stockHelper).Single(c => c.ReturnType.Name == "ItemDBInfo" && c.Parameters.Count == 1 && c.Parameters[0].ParameterType.Name == "Int32"));
        MethodSig("lifeConsumableCount", Calls(stockHelper).Single(c => c.ReturnType.Name == "Int32" && c.Parameters.Count == 1 && c.Parameters[0].ParameterType.Name == "Int32"));
        Method("currencyItemCount", Calls(stockHelper).Single(c => c.ReturnType.Name == "Int64" && c.Parameters.Count == 3 && c.Parameters[1].ParameterType.Name == "Int32" && c.Parameters[2].ParameterType.Name == "Boolean"));

        // 4. BaseEntity from HUD.OnHitEntity, plus MasterCtx & CombatCtx (FieldEventRunner TickBase contexts)
        var hud = T("Life.LifeAction.LifeActionGameFieldDefaultUI");
        var onHit = M(hud, "OnHitEntity");
        var baseEntity = onHit.Parameters[2].ParameterType.Resolve();

        var masterCtx = module.Types.Single(t => !t.IsValueType && t.Methods.Any(m => m.Name == "UpdateTick") && t.Properties.Any(p => p.PropertyType.Name == "LifeActionMasterInfo"));
        TypeName("masterCtxType", masterCtx);
        Method("masterInfoGetter", masterCtx.Properties.Single(p => p.PropertyType.Name == "LifeActionMasterInfo").GetMethod);

        var combatCtx = module.Types.Single(t => !t.IsValueType && t.BaseType?.Name != "MonoBehaviour" && t.Name != "LifeActionEntityViewController" &&
            t.Methods.Any(m => m.Name == "UpdateTick") &&
            t.Fields.Any(f => f.FieldType is GenericInstanceType g && g.GenericArguments.Count == 2 && g.GenericArguments[1].Name == "LifeActionControllerBase"));
        TypeName("combatCtxType", combatCtx);
        var ctrlDictField = combatCtx.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "Dictionary`2" && g.GenericArguments[0].Name == "Int32" && g.GenericArguments[1].Name == "LifeActionControllerBase");
        Field("combatControllersField", ctrlDictField);
        var entDictField = combatCtx.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "Dictionary`2" && g.GenericArguments[0].Name == "Int32" && g.GenericArguments[1].FullName == baseEntity.FullName);
        Field("combatEntitiesField", entDictField);
        Method("combatCanPlayerDash", combatCtx.Properties.Single(p => p.PropertyType.Name == "Boolean" && p.GetMethod != null && Calls(p.GetMethod).Any(c => c.Name == "CanSetAnimationState")).GetMethod);

        // 5. BaseEntity / PlayerEntity / MonsterEntity getters from HUD & ButtonInfo IL
        var onHitCalls = onHit.Body.Instructions.Where(i => i.Operand is MethodReference mr && mr.DeclaringType.FullName == baseEntity.FullName).Select(i => (MethodReference)i.Operand).ToList();
        var onHitInts = onHitCalls.Where(c => c.ReturnType.Name == "Int32").ToList();
        if (onHitInts.Count < 3) throw new InvalidOperationException("TerritoryDefense OnHitEntity HP contract changed");
        Method("entityId", onHitInts[0]);
        Method("entityHp", onHitInts[1]);
        Method("entityMaxHp", onHitInts[2]);
        var entityTypeMethod = onHitCalls.First(c => c.ReturnType.Resolve()?.IsEnum == true);
        var entityTypeEnum = entityTypeMethod.ReturnType.Resolve();
        foreach (var (ename, eval) in new[] { ("Player", 0), ("Monster", 1), ("Boss", 2) })
            if (Convert.ToInt32(entityTypeEnum.Fields.Single(f => f.Name == ename).Constant) != eval)
                throw new InvalidOperationException("TerritoryDefense EntityType enum meanings changed");
        Method("entityType", entityTypeMethod);

        // BaseEntity live stat lookup (MoveSpeed & AttackSpeed, reflects Set 7 and Boss 53111 self-buffs in real time)
        var getStatMethod = baseEntity.Methods.Single(m => m.ReturnType.Name == "Double" && m.Parameters.Count == 1 &&
            m.Parameters[0].ParameterType.Resolve() is { IsEnum: true } se &&
            se.Fields.Any(f => f.Name == "MoveSpeed") &&
            se.Fields.Any(f => f.Name == "AttackSpeed"));
        var statTypeEnum = getStatMethod.Parameters[0].ParameterType.Resolve();
        TypeName("statTypeEnumType", statTypeEnum);
        names.Add("statMoveSpeed", Convert.ToInt32(statTypeEnum.Fields.Single(f => f.Name == "MoveSpeed").Constant).ToString());
        names.Add("statAttackSpeed", Convert.ToInt32(statTypeEnum.Fields.Single(f => f.Name == "AttackSpeed").Constant).ToString());
        Method("entityGetStat", getStatMethod);

        // Stamina from CharDashInfo Slider update
        var btnInfo = T("Life.LifeAction.LifeActionGameButtonInfo");
        var dashInfo = btnInfo.NestedTypes.Single(nt => nt.Name == "CharDashInfo");
        var dashRefresh = dashInfo.Methods.Single(m => m.HasBody && Calls(m).Any(c => c.DeclaringType.Name == "Slider" && c.Name == "set_value"));
        var staminaCalls = Calls(dashRefresh).Where(c => c.ReturnType.Name == "Single" && c.Parameters.Count == 0 && c.DeclaringType.FullName != "UnityEngine.Time").ToList();
        if (staminaCalls.Count < 2) throw new InvalidOperationException("TerritoryDefense Stamina contract changed");
        Method("playerStamina", staminaCalls[0]);
        Method("playerMaxStamina", staminaCalls[1]);

        // SkillSlot enum & CanUseSkill
        var clickSkill = M(hud, "ClickSkillButtonByGamePad");
        var skillSlotEnum = clickSkill.Parameters[0].ParameterType.Resolve();
        foreach (var (ename, eval) in new[] { ("Default", 0), ("Skill1", 1), ("Skill2", 2), ("Skill3", 3) })
            if (Convert.ToInt32(skillSlotEnum.Fields.Single(f => f.Name == ename).Constant) != eval)
                throw new InvalidOperationException("TerritoryDefense SkillSlot enum meanings changed");
        TypeName("skillSlotEnumType", skillSlotEnum);
        var refreshSkill = M(btnInfo, "RefreshSkillInfo");
        Method("playerCanUseSkill", Calls(refreshSkill).Single(c => c.ReturnType.Name == "Boolean" && c.Parameters.Count == 1 && c.Parameters[0].ParameterType.FullName == skillSlotEnum.FullName));

        // MonsterEntity grade enum (Easy=1, Normal=2, Elite=3)
        var monsterEntity = module.Types.Single(t => t.BaseType?.FullName == baseEntity.FullName &&
            t.Properties.Any(p => p.PropertyType.Resolve() is { IsEnum: true } e && e.Fields.Any(f => f.Name == "Elite")));
        var monsterGradeProp = monsterEntity.Properties.Single(p => p.PropertyType.Resolve() is { IsEnum: true } e && e.Fields.Any(f => f.Name == "Elite"));
        if (Convert.ToInt32(monsterGradeProp.PropertyType.Resolve().Fields.Single(f => f.Name == "Elite").Constant) != 3)
            throw new InvalidOperationException("TerritoryDefense MonsterGrade enum changed");
        Method("monsterGrade", monsterGradeProp.GetMethod);
        Field("monsterPhasesField", monsterEntity.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionPhaseTable"));
        Field("monsterCurPhaseField", monsterEntity.Fields.Single(f => f.FieldType.Name == "LifeActionPhaseTable"));
        Field("monsterSeqIdxField", monsterEntity.Fields.Single(f => f.FieldType.Name == "Int32" && !f.Name.EndsWith("k__BackingField")));

        // 6. ActiveRange & RangeCtx (catches un-telegraphed Boss 5 53123 aura & Char 102 Tornado)
        var activeRange = module.Types.Single(t => !t.IsValueType && t.Fields.Any(f => f.FieldType.Name == "LifeActionRangeSkillTable"));
        var rangeCtx = module.Types.Single(t => t.Fields.Any(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].FullName == activeRange.FullName));
        TypeName("rangeCtxType", rangeCtx);
        Field("rangeListField", rangeCtx.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].FullName == activeRange.FullName));
        var rangeCtor = activeRange.Methods.Single(m => m.IsConstructor && m.Parameters.Count == 5 && m.Parameters[2].ParameterType.Name == "LifeActionRangeSkillTable");
        var casterBackingField = (FieldReference)rangeCtor.Body.Instructions.Single(i => i.OpCode == OpCodes.Stfld && i.Previous.OpCode == OpCodes.Ldarg_1).Operand;
        Method("rangeCasterId", activeRange.Properties.Single(p => p.GetMethod != null && p.GetMethod.Body.Instructions.Any(i => i.Operand is FieldReference f && f.Name == casterBackingField.Name)).GetMethod);
        Method("rangeTable", activeRange.Properties.Single(p => p.PropertyType.Name == "LifeActionRangeSkillTable").GetMethod);
        var rangeV3Props = activeRange.Properties.Where(p => p.PropertyType.FullName == "UnityEngine.Vector3" && p.GetMethod != null && p.SetMethod != null).ToList();
        if (rangeV3Props.Count != 2) throw new InvalidOperationException("TerritoryDefense ActiveRange Vector3 contract changed");
        Method("rangePos", rangeV3Props[0].GetMethod);
        Method("rangeForward", rangeV3Props[1].GetMethod);
        Method("rangeElapsed", activeRange.Properties.Single(p => p.PropertyType.Name == "Double" && p.GetMethod != null && p.SetMethod != null).GetMethod);
        Method("rangeDuration", activeRange.Properties.Single(p => p.PropertyType.Name == "Double" && p.GetMethod != null && p.SetMethod == null).GetMethod);
        Field("rangeHitCountField", activeRange.Fields.Single(f => f.FieldType.Name == "Int32" && !f.Name.EndsWith("k__BackingField")));

        // 7. ActiveProjectile & ProjCtx
        var activeProj = module.Types.Single(t => !t.IsValueType && t.Fields.Any(f => f.FieldType.Name == "LifeActionProjectileSkillTable"));
        var projCtx = module.Types.Single(t => t.Fields.Any(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].FullName == activeProj.FullName));
        TypeName("projCtxType", projCtx);
        Field("projListField", projCtx.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].FullName == activeProj.FullName));
        Method("projGameObject", activeProj.Properties.Single(p => p.PropertyType.FullName == "UnityEngine.GameObject").GetMethod);
        Method("projTable", activeProj.Properties.Single(p => p.PropertyType.Name == "LifeActionProjectileSkillTable").GetMethod);
        Method("projCaster", activeProj.Properties.Single(p => p.PropertyType.FullName == baseEntity.FullName).GetMethod);
        var projInit = activeProj.Methods.Single(m => m.HasBody && m.Parameters.Count == 6 && m.Parameters[0].ParameterType.Name == "LifeActionProjectileSkillTable");
        var projPosSetter = (MethodReference)projInit.Body.Instructions.First(i => i.Operand is MethodReference mr && mr.DeclaringType.FullName == activeProj.FullName && mr.Parameters.Count == 1 && mr.Parameters[0].ParameterType.FullName == "UnityEngine.Vector3" && i.Previous?.OpCode == OpCodes.Ldarg_3).Operand;
        var projDirSetter = (MethodReference)projInit.Body.Instructions.First(i => i.Operand is MethodReference mr && mr.DeclaringType.FullName == activeProj.FullName && mr.Parameters.Count == 1 && mr.Parameters[0].ParameterType.FullName == "UnityEngine.Vector3" && i.Previous?.Operand is MethodReference pm && pm.Name == "get_normalized").Operand;
        Method("projPos", activeProj.Properties.Single(p => p.SetMethod?.FullName == projPosSetter.FullName).GetMethod);
        Method("projDir", activeProj.Properties.Single(p => p.SetMethod?.FullName == projDirSetter.FullName).GetMethod);

        // 8. LifeActionIndicator private table & elapsed fields, plus zero-scan ViewController active lists
        var ind = T("Life.LifeAction.LifeActionIndicator");
        Field("indicatorTableField", ind.Fields.Single(f => f.FieldType.Name == "LifeActionIndicatorUITable"));
        Field("indicatorElapsedField", ind.Fields.Single(f => f.FieldType.Name == "Double"));
        var showInd = ind.Methods.Single(m => m.Name == "Show" && m.Parameters.Count == 6);
        Field("indicatorSpeedMultField", (FieldReference)showInd.Body.Instructions.Single(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference f && f.FieldType.Name == "Single" && i.Previous?.Operand is ParameterReference pr && pr.Index == 3).Operand);
        var evc = T("Life.LifeAction.LifeActionEntityViewController");
        Field("entityViewIndicatorCtrlField", evc.Fields.Single(f => f.FieldType.Name == "LifeActionIndicatorController"));
        var indCtrl = T("Life.LifeAction.LifeActionIndicatorController");
        Field("indicatorListField", indCtrl.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].Name == "LifeActionIndicator"));
        var rwc = T("Life.LifeAction.LifeActionRewardItemViewController");
        Field("rewardItemListField", rwc.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "List`1" && g.GenericArguments[0].Name == "LifeActionRewardItem"));

        // 8b. SkillRunner semantic bindings (predicts untelegraphed TargetSkill, RangeSkill, and ProjectileSkill before impact)
        var skillRunner = module.Types.Single(t => !t.IsValueType &&
            t.Fields.Any(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionTargetSkillTable") &&
            t.Fields.Any(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionRangeSkillTable") &&
            t.Fields.Any(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionProjectileSkillTable"));
        Method("entitySkillRunner", baseEntity.Properties.Single(p => p.PropertyType.FullName == skillRunner.FullName && p.GetMethod != null).GetMethod);
        var srStateProp = skillRunner.Properties.Single(p => p.GetMethod != null && p.PropertyType.Resolve()?.IsEnum == true);
        var srStateEnum = srStateProp.PropertyType.Resolve();
        foreach (var (ename, eval) in new[] { ("None", 0), ("Wait", 1), ("OnProgress", 2) })
            if (Convert.ToInt32(srStateEnum.Fields.Single(f => f.Name == ename).Constant) != eval)
                throw new InvalidOperationException("TerritoryDefense SkillRunner state enum changed");
        Method("srState", srStateProp.GetMethod);
        Method("srTarget", skillRunner.Properties.Single(p => p.GetMethod != null && p.PropertyType.FullName == baseEntity.FullName).GetMethod);
        Field("srTargetListField", skillRunner.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionTargetSkillTable"));
        Field("srRangeListField", skillRunner.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionRangeSkillTable"));
        Field("srProjListField", skillRunner.Fields.Single(f => f.FieldType is GenericInstanceType g && g.ElementType.Name == "IReadOnlyList`1" && g.GenericArguments[0].Name == "LifeActionProjectileSkillTable"));
        var srCtor3 = skillRunner.Methods.Single(m => m.IsConstructor && m.Parameters.Count == 3);
        Field("srHasEnemyTargetField", (FieldReference)srCtor3.Body.Instructions.Single(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference f && f.FieldType.Name == "Boolean").Operand);
        var srTick = skillRunner.Methods.Single(m => m.HasBody &&
            Calls(m).Any(c => c.DeclaringType.Name == "LifeActionTargetSkillTable" && c.Name == "get_ActionTime") &&
            Calls(m).Any(c => c.DeclaringType.Name == "LifeActionRangeSkillTable" && c.Name == "get_ActionTime") &&
            Calls(m).Any(c => c.DeclaringType.Name == "LifeActionProjectileSkillTable" && c.Name == "get_ActionTime"));
        Method("srSpeedMult", Calls(srTick).First(c => c.DeclaringType.FullName == skillRunner.FullName && c.Parameters.Count == 0 && c.ReturnType.Name == "Single"));
        var srElapsedField = srTick.Body.Instructions
            .Where(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference f && f.FieldType.Name == "Double" && i.Previous?.OpCode == OpCodes.Add)
            .Select(i => (FieldReference)i.Operand)
            .Single();
        Field("srElapsedField", srElapsedField);
        var srTickIntStflds = srTick.Body.Instructions.Where(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference f && f.FieldType.Name == "Int32").Select(i => (FieldReference)i.Operand).ToList();
        if (srTickIntStflds.Count != 3) throw new InvalidOperationException("TerritoryDefense SkillRunner index fields contract changed");
        Field("srTargetIdxField", srTickIntStflds[0]);
        Field("srRangeIdxField", srTickIntStflds[1]);
        Field("srProjIdxField", srTickIntStflds[2]);

        var monsterSkillTick = monsterEntity.Methods.Single(m => m.HasBody && m.Parameters.Count == 1 && m.Parameters[0].ParameterType.Name == "Single" && Calls(m).Any(c => c.FullName == srTick.FullName));
        Field("monsterNextSeqDelayField", monsterSkillTick.Body.Instructions
            .Where(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference f && f.FieldType.Name == "Double" && f.DeclaringType.FullName == monsterEntity.FullName)
            .Select(i => (FieldReference)i.Operand)
            .Single());

        // 9. Validate every unobfuscated reflection contract so game updates fail fast during --check-client
        var equipTabMode = M(T("Life.LifeAction.AvatarActionMonsterHuntUI_EquipTab"), "get_CurrentMode").ReturnType.Resolve();
        if (Convert.ToInt32(equipTabMode.Fields.Single(f => f.Name == "Dismantle").Constant) != 2)
            throw new InvalidOperationException("TerritoryDefense EquipTab mode enum changed");
        var rewardState = M(T("Life.LifeAction.LifeActionRewardItem"), "get_State").ReturnType.Resolve();
        foreach (var (ename, eval) in new[] { ("Idle", 1), ("Looting", 2), ("FlyToPlayer", 3), ("Done", 4) })
            if (Convert.ToInt32(rewardState.Fields.Single(f => f.Name == ename).Constant) != eval)
                throw new InvalidOperationException("TerritoryDefense RewardItem State enum changed");

        foreach (var contract in new Dictionary<string, string>
        {
            ["UIBase"] = "IsAvailableClick",
            ["UIAnimationController"] = "IsPlaying",
            ["GameFieldManager"] = "Instance,FieldEventRunner",
            ["FieldEvent.Common.FieldEventRunner"] = "IsInitialized,IsRunning",
            ["Life.LifeAction.LifeActionMasterInfo"] = "BattleId,StageId,IsClearStage,Rewards",
            ["Life.LifeAction.LifeActionControllerBase"] = "EntityIndex,IsSkillInProgress,IsDashing,IsDead,CanMove,WorldCenterPosition",
            ["Life.LifeAction.LifeActionPlayerController"] = "Foward,InputDirection",
            ["Life.LifeAction.LifeActionMonsterController"] = "Foward,SpawnPosition,SpawnIndex",
            ["Life.LifeAction.LifeActionGameFieldDefaultUI"] = "IsBossAlertPlaying",
            ["Life.LifeAction.LifeActionIndicator"] = "RangeType,CasterEntityIndex,IsExpired",
            ["Life.LifeAction.LifeActionRewardItem"] = "RewardInfo,IsDone,State,IsAutoCollect,GroundPosition",
            ["Life.LifeAction.AvatarActionMonsterHuntUI"] = "SelectedCharIndex",
            ["Life.LifeAction.AvatarActionMonsterHuntUI_EquipTab"] = "CurrentMode",
            ["Proto.Design.common.LifeActionDefaultTable"] = "DefaultArtifactSlotCount,DashCost,DashSpeed,DashTime",
            ["Proto.Design.common.LifeActionStageTable"] = "Id,Mode,Stage,MapId,RewardPreviewId",
            ["Proto.Design.common.LifeActionCharTable"] = "Id,AttackType",
            ["Proto.Design.common.LifeActionArtifactTable"] = "Id,Grade,SetType,PartsType,AttackType,MaxLevel,GrowthGroupId",
            ["Proto.Design.common.LifeActionArtifactSetTable"] = "SetType,StatsType,CalculationType,Value",
            ["Proto.Design.common.LifeActionArtifactGrowthTable"] = "UpgradeItemType,UpgradeItemId,UpgradeItemCount,UpgradePriceType,UpgradePriceId,UpgradePriceCount",
            ["Proto.Design.common.LifeActionArtifactCombineTable"] = "CombinePriceType,CombinePriceId,CombinePriceCount",
            ["Proto.Design.common.LifeActionRewardPreviewTable"] = "RewardId,RewardType",
            ["Proto.Design.common.LifeActionCharSkillGroupTable"] = "NormalAttackSkillGroupId,FirstActiveSkillGroupId,SecondActiveSkillGroupId,SpecialActiveSkillGroupId",
            ["Proto.Design.common.LifeActionSkillTable"] = "Id,ItemCount",
            ["Proto.Design.common.LifeActionIndicatorUITable"] = "GroupId,RangeType,RangeRadius,RangeAngle,RangeOffset,GageFullChargeTime,Duration",
            ["Proto.Design.common.LifeActionPhaseTable"] = "HpCondition,AttackRange,Sequence,IsMoveActive,RangeSkillGroupId,TargetSkillGroupId,NextSequenceDelay,SkillActionTime",
            ["Proto.Design.common.LifeActionTargetSkillTable"] = "GroupId,ActionTime",
            ["Proto.Design.common.LifeActionRangeSkillTable"] = "GroupId,ActionTime,RangeType,RangeRadius,RangeAngle,RangeOffset,RangeDuration,RangeHitPeriod,MoveRange,MoveSpeed,MoveX,MoveZ",
            ["Proto.Design.common.LifeActionProjectileSkillTable"] = "GroupId,ActionTime,ProjectileAngle,ProjectileSpeed,ProjectileDistance,RangeRadius,ProjectileOffsetFront,ProjectileOffsetSide",
            ["Proto.Net.LifeActionCurrentStatusInfo"] = "ManaCrystal,ArtifactCount,CollectionArtifactId",
            ["Proto.Net.LifeActionManagementStatusInfo"] = "LastCharacterId,Character",
            ["Proto.Net.LifeActionBattleInfo"] = "BattleId,StageId,CharacterId,SpawnInfo",
            ["Proto.Net.LifeActionSpawnInfo"] = "SpawnIndex,RewardInfo",
            ["Proto.Net.LifeActionRewardInfo"] = "ItemType,ItemId,ItemCount",
            ["Proto.Net.LifeActionStageInfo"] = "ClearCount,BestBossDefeatTimeMs",
            ["Proto.Net.LifeActionCharacterManagementInfo"] = "CharacterId,SkillLevel,EquippedArtifact",
            ["Proto.Net.LifeActionSkillLevelInfo"] = "SkillGroupId,Level",
            ["Proto.Net.LifeActionManagementArtifactInfo"] = "Artifact,EquipCharacterId,IsLock",
            ["Proto.Net.LifeActionArtifactInfo"] = "ArtifactInstanceId,ArtifactId,Grade,Level,IsActive,MainOption,SubOption",
            ["Proto.Net.LifeActionArtifactOptionInfo"] = "StatsType,CalculationType,Value,GrowthValue",
            ["Proto.Net.ItemDBInfo"] = "Count"
        })
            foreach (string prop in contract.Value.Split(','))
                _ = M(T(contract.Key), "get_" + prop);

        foreach (var contract in new Dictionary<string, string>
        {
            ["Life.LifeAction.AvatarActionMonsterHuntUI"] = "_infoTab,_artifactTab",
            ["Life.LifeAction.AvatarActionMonsterHuntUI_InfoTab"] = "_enterButton",
            ["Life.LifeAction.AvatarActionMonsterHuntUI_EquipTab"] = "_dismantlePanel,_dismantleBtn",
            ["Life.LifeAction.AvatarActionDismantlePanel"] = "_equipListPanel,_optionBtn,_optionRoot,_grade1All,_grade2All,_grade3All,_eforceInclude,_okBtn,_cancelBtn",
            ["Life.LifeAction.AvatarActionDecompositionPopupUI"] = "_okBtn,_cancelBtn",
            ["Life.LifeAction.AvatarActionStageUI"] = "_enterBattle",
            ["Life.LifeAction.LifeActionRightResultUI"] = "_nextBtn,_retryBtn,_exitBtn",
            ["Life.LifeAction.LifeActionMapAddOn"] = "_bossRoom",
            ["Life.LifeAction.LifeActionBossRoom"] = "_onEnterCollider"
        })
            foreach (string field in contract.Value.Split(','))
                _ = T(contract.Key).Fields.Single(f => f.Name == field);

        foreach (var contract in new Dictionary<string, string>
        {
            ["Life.LifeAction.AvatarActionMonsterHuntUI"] = "SelectCharIndex,SelectTabMenu,GetCharData,RefreshSelectedCharacter",
            ["Life.LifeAction.AvatarActionEquipmentListPanel"] = "GetDismantleSet",
            ["Life.LifeAction.AvatarActionStageUI"] = "OnSelectModeIndex,OnSelectStageIndex,GetSelectedStageTable,OnClickUI",
            ["Life.LifeAction.LifeActionPlayerController"] = "SetInputDirection,LookAtPosition",
            ["Life.LifeAction.LifeActionEntityViewController"] = "SkipBossAppear",
            ["Life.LifeAction.LifeActionGameFieldDefaultUI"] = "ClickDashButtonByGamePad,ClickSkillButtonByGamePad,ClickPauseButtonByGamePad,SetMiniMapLootingType",
            ["Life.LifeAction.LifeActionRightResultUI"] = "ClickExitButtonByGamePad,ClickRetryButtonByGamePad,ClickNextButtonByGamePad",
            ["Life.LifeAction.AvatarActionResultPopupUI"] = "ClickExitButtonByGamePad,ClickRetryButtonByGamePad",
            ["Life.LifeAction.AvatarActionPausePopupUI"] = "ClickGiveUpButtonByGamePad,ClickContinueButtonByGamePad",
            ["Life.LifeAction.AvatarActionBattleGiveUpPopupUI"] = "ClickOkButtonByGamePad,ClickCancelButtonByGamePad",
            ["Life.LifeAction.LifeActionBossRoom"] = "IsOverlapping"
        })
            foreach (string methodName in contract.Value.Split(','))
                if (!T(contract.Key).Methods.Any(m => m.Name == methodName))
                    throw new InvalidOperationException($"Missing method {contract.Key}.{methodName}");

        var sources = DustweaveSharedResources.Names(typeof(TerritoryDefenseCompiler).Assembly)
            .Where(n => (n.StartsWith("TerritoryDefense.") && n.EndsWith(".cs")) || n.StartsWith("Hook.Ipc."))
            .Select(n => CSharpSyntaxTree.ParseText(Encoding.UTF8.GetString(DailyHookCompiler.Resource(n)), path: n))
            .ToList();
        sources.Add(CSharpSyntaxTree.ParseText(
            "namespace Dustweave.TerritoryDefense.Runtime { static class Bindings { public static readonly System.Collections.Generic.Dictionary<string,string> Names=new System.Collections.Generic.Dictionary<string,string>{" +
            string.Join(",", names.Select(p => "{" + JsonSerializer.Serialize(p.Key) + "," + JsonSerializer.Serialize(p.Value) + "}")) +
            "}; } }"));
        sources.Add(CSharpSyntaxTree.ParseText(
            "namespace BD2.LocalIpc { public static class Build { public const string Fingerprint=" + JsonSerializer.Serialize(Fingerprint) + "; } }"));

        var references = new List<MetadataReference>();
        foreach (string file in Directory.EnumerateFiles(managed, "*.dll"))
            try { references.Add(MetadataReference.CreateFromFile(file)); } catch (BadImageFormatException) { }
        references.Add(MetadataReference.CreateFromImage(DailyHookCompiler.Resource("BD2Daily.Harmony.dll")));

        var compilation = CSharpCompilation.Create(
            "Dustweave.TerritoryDefense.Runtime." + Fingerprint[..12],
            sources,
            references,
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, optimizationLevel: OptimizationLevel.Release, platform: Platform.X64, deterministic: true));
        using var output = new MemoryStream();
        var emit = compilation.Emit(output, manifestResources: [new ResourceDescription("TerritoryDefense.Harmony.dll", () => new MemoryStream(DailyHookCompiler.Resource("BD2Daily.Harmony.dll")), true)]);
        if (!emit.Success)
            throw new InvalidOperationException(string.Join("\n", emit.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error).Take(25)));
        return output.ToArray();
    }
}
