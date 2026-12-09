using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using Proto.Design.common;
using Proto.Local;
using Proto.Net;
using UnityEngine;
using gamfs;
using gamfs.GameFieldDefaultUI;

namespace BD2Daily.Live {
 [DataContract] internal sealed class QuickbarSlotState {
  [DataMember] public int Slot,Group,Kind,SkillId,Catalyst,Level;
  [DataMember] public long Character;
  [DataMember] public double Value0,Value1;
  [DataMember] public bool Active,Ready;
  [DataMember] public string Reason="";
 }
 [DataContract] internal sealed class QuickbarSlotEntry {
  [DataMember] public int Slot,Group,Kind,SkillId,Catalyst,Level,TypeOrder;
  [DataMember] public long Character;
  [DataMember] public double Value0,Value1;
 }
 [DataContract] internal sealed class QuickbarPresetPageState {
  [DataMember] public int Page;
  [DataMember] public QuickbarSlotEntry[] Entries=new QuickbarSlotEntry[0];
 }
 [DataContract] internal sealed class QuickbarTalentCandidate {
  [DataMember] public long Character;
  [DataMember] public int Group,Kind,SkillId,Catalyst,Level;
  [DataMember] public double Value0,Value1;
  [DataMember] public bool Restricted;
 }
 [DataContract] internal sealed class QuickbarState {
  [DataMember] public bool Available,TempOnly,LocalDbLoaded,HasBackup;
  [DataMember] public int ActivePage;
  [DataMember] public string Gate="";
  [DataMember] public QuickbarSlotState[] VisibleSlots=new QuickbarSlotState[0];
  [DataMember] public QuickbarPresetPageState[] Pages=new QuickbarPresetPageState[0];
  [DataMember] public QuickbarTalentCandidate[] Candidates=new QuickbarTalentCandidate[0];
 }

 internal static class FieldQuickbarNative {
  const BindingFlags InstFlags=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
  const BindingFlags StaticFlags=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;

  static readonly FieldInfo fieldInteraction=typeof(GameFieldDefaultUI).GetField("_interactionButtonInfo",InstFlags);
  static readonly FieldInfo fieldPreset1=typeof(InteractionButtonInfo).GetField("_presetFirst",InstFlags);
  static readonly FieldInfo fieldPreset2=typeof(InteractionButtonInfo).GetField("_presetSecond",InstFlags);
  static readonly FieldInfo fieldPreset3=typeof(InteractionButtonInfo).GetField("_presetThird",InstFlags);
  static readonly FieldInfo fieldPresetItems=typeof(InteractionButtonInfo).GetField("_presetItems",InstFlags);
  static readonly FieldInfo fieldBtnSelected=typeof(PresetTalentButton).GetField("_isSelected",InstFlags);
  static readonly FieldInfo fieldBtnMain=typeof(PresetTalentButton).GetField("_goMain",InstFlags);

  static readonly Type itemType=typeof(InteractionButtonInfo.PresetTalentItem);
  static readonly FieldInfo fieldItemMain=itemType.GetField("_goMain",InstFlags);
  static readonly FieldInfo fieldItemBlock=itemType.GetField("_goBlock",InstFlags);
  static readonly FieldInfo fieldItemCooltime=itemType.GetField("_goCooltime",InstFlags);
  static readonly FieldInfo fieldItemDisableIcon=itemType.GetField("_sprIconTalentDisable",InstFlags);
  static readonly FieldInfo fieldItemRegist=itemType.GetField("_isRegistChar",InstFlags);
  static readonly FieldInfo fieldItemBanChar=itemType.GetField("_isBanChar",InstFlags);
  static readonly FieldInfo fieldItemTempChar=itemType.GetField("_isTempChar",InstFlags);
  static readonly FieldInfo fieldItemDead=itemType.GetField("_isDead",InstFlags);
  static readonly FieldInfo fieldItemBanPack=itemType.GetField("_isBanPack",InstFlags);

  static readonly FieldInfo fieldLocalLoaded=typeof(ClientLocalInfo).GetField("_bLoadDB",StaticFlags);
  static readonly FieldInfo fieldPresetDic=typeof(ClientLocalInfo).GetField("_presetInfoDic",StaticFlags);

  sealed class BackupEntry {
   public int Slot,TypeOrder,ClassType;
   public long Character;
  }
  sealed class InProcessBackup {
   public string AccountKey="";
   public int Page,ActivePage;
   public BackupEntry[] Entries=new BackupEntry[0];
  }
  static InProcessBackup pendingBackup;
  internal static bool HasPendingBackup { get { return pendingBackup!=null; } }

  static bool LocalDbLoaded(){
   try{return fieldLocalLoaded!=null&&(bool)fieldLocalLoaded.GetValue(null);}
   catch{return false;}
  }

  static InteractionButtonInfo GetInteraction(GameFieldDefaultUI ui){
   if(ui==null||fieldInteraction==null)return null;
   return fieldInteraction.GetValue(ui) as InteractionButtonInfo;
  }

  static GameFieldDefaultUI ActiveFieldUi(){
   return Bridge.Find(typeof(GameFieldDefaultUI)).Cast<GameFieldDefaultUI>().FirstOrDefault(x=>x!=null&&x.gameObject.activeInHierarchy);
  }

  static PresetTalentButton PageButton(InteractionButtonInfo interaction,int page){
   if(interaction==null)return null;
   var f=page==1?fieldPreset1:page==2?fieldPreset2:page==3?fieldPreset3:null;
   return f==null?null:f.GetValue(interaction) as PresetTalentButton;
  }

  static int DetectActivePage(InteractionButtonInfo interaction){
   if(interaction==null||fieldBtnSelected==null)return 0;
   for(int p=1;p<=3;p++){
    var btn=PageButton(interaction,p);
    if(btn!=null&&(bool)fieldBtnSelected.GetValue(btn))return p;
   }
   return 0;
  }

  static TalentSkillTable ResolveSkill(CharDBInfo ch,out TalentTable talent){
   talent=null;
   if(ch==null||ch.TalentLevel<=0)return null;
   var charTable=ὢὭὤὣὠὦὥὠὢὣὩ.ὣὢὨὠὦὥὯὢὥὠὪ(ch.Id);
   if(charTable==null||charTable.TalentId<=0)return null;
   talent=ὯὤὮὦὮὬὨὢὩὪὦ.ὮὠὯὦὥὤὣὯὣὥὭ(charTable.TalentId);
   if(talent==null)return null;
   return ὯὤὮὦὮὬὨὢὩὪὦ.ὩὫὩὤὤὤὢὣὥὤὨ(talent.TalentSkillGroupId,ch.TalentLevel);
  }

  static double ValueAt(TalentSkillTable skill,int index){
   return skill!=null&&skill.ValueList!=null&&skill.ValueList.Count>index?(double)skill.ValueList[index]:0;
  }

  static string ManagerGate(int kind){
   if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ==null||BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")return "talent_reject:not_field_idle";
   var manager=TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ;
   var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
   var player=field==null?null:field.ὪὨὯὢὫὮὨὩὮὡὬ;
   if(manager==null||player==null)return "talent_reject:field_unavailable";
   if(manager.ὧὪὯὮὬὧὪὤὩὩὦ)return "talent_wait:field_skill";
   var animGetter=player.GetType().GetMethod("get_AnimationController",InstFlags);
   var animation=animGetter==null?null:animGetter.Invoke(player,null);
   if(animation==null)return "talent_reject:animation_unavailable";
   var playGetter=animation.GetType().GetMethod("get_IsPlayTalentAnimation",InstFlags);
   if(playGetter!=null&&(bool)playGetter.Invoke(animation,null))return "talent_wait:animation";
   var attemptField=manager.GetType().GetField("_isAlreadyTalentSkillAttempted",InstFlags);
   if(attemptField!=null&&(bool)attemptField.GetValue(manager))return "talent_wait:attempt_latch";
   if(kind>0){
    if((kind==6||kind==12)&&manager.IsTalentSkillReseaching((ὪὯὯὢὨὮὨὠὥὤὬ)kind))return "talent_wait:research_active";
    if((kind==2||kind==13||kind==17)&&manager.IsTalentSkillDurationing((ὪὯὯὢὨὮὨὠὥὤὬ)kind))return "talent_wait:duration_active";
   }
   return "";
  }

  static string InspectSlot(InteractionButtonInfo.PresetTalentItem item,out CharDBInfo ch,out TalentSkillTable skill){
   ch=null;skill=null;
   if(item==null)return "slot_missing";
   var goMain=fieldItemMain==null?null:fieldItemMain.GetValue(item) as GameObject;
   if(goMain==null||!goMain.activeInHierarchy)return "slot_hidden";
   bool regist=fieldItemRegist!=null&&(bool)fieldItemRegist.GetValue(item);
   long inven=item.CharInvenIndex;
   if(!regist||inven<=0)return "slot_empty";
   if(fieldItemBanChar!=null&&(bool)fieldItemBanChar.GetValue(item))return "character_pack_restricted";
   if(fieldItemTempChar!=null&&(bool)fieldItemTempChar.GetValue(item))return "character_temp_restricted";
   if(fieldItemDead!=null&&(bool)fieldItemDead.GetValue(item))return "character_dead";
   if(fieldItemBanPack!=null&&(bool)fieldItemBanPack.GetValue(item))return "pack_restricted";
   var goBlock=fieldItemBlock==null?null:fieldItemBlock.GetValue(item) as GameObject;
   if(goBlock!=null&&goBlock.activeSelf)return "slot_blocked";
   var goCool=fieldItemCooltime==null?null:fieldItemCooltime.GetValue(item) as GameObject;
   if(goCool!=null&&goCool.activeSelf)return "cooldown";
   var disableIcon=fieldItemDisableIcon==null?null:fieldItemDisableIcon.GetValue(item) as MonoBehaviour;
   if(disableIcon!=null&&disableIcon.gameObject.activeSelf)return "slot_disabled";
   ch=ὣὡὧὡὦὣὣὬὨὪὫ.ὣὢὨὠὦὥὯὢὥὠὪ(inven);
   if(ch==null)return "character_missing";
   if(ch.Hp<=0)return "character_dead";
   if(ὢὭὤὣὠὦὥὠὢὣὩ.ὬὧὣὮὧὣὭὩὪὪὬ(ch))return "character_pack_restricted";
   TalentTable talent;
   skill=ResolveSkill(ch,out talent);
   if(skill==null)return "skill_missing";
   if(!LiveProtocol.FieldTalentClass(skill.ClassType))return "unsupported_field_skill";
   if(ὣὡὧὡὦὣὣὬὨὪὫ.ὭὨὣὥὧὨὮὪὯὯὠ(ὥὯὯὠὣὪὦὢὫὠὮ.Catalyst)<skill.CatalystValue)return "catalyst_insufficient";
   return "";
  }

  internal static QuickbarState Capture(){
   var state=new QuickbarState{HasBackup=pendingBackup!=null,LocalDbLoaded=LocalDbLoaded()};
   try{
    var packMgr=Singleton<PackManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
    bool tempOnly=packMgr!=null&&packMgr.IsUsingOnlyCharTemp();
    state.TempOnly=tempOnly;
    var fieldUi=ActiveFieldUi();
    var interaction=GetInteraction(fieldUi);
    bool avail=fieldUi!=null&&interaction!=null&&interaction.gameObject.activeInHierarchy&&!tempOnly&&state.LocalDbLoaded;
    state.Available=avail;
    state.Gate=ManagerGate(0);
    if(interaction!=null){
     state.ActivePage=DetectActivePage(interaction);
     var items=fieldPresetItems==null?null:fieldPresetItems.GetValue(interaction) as InteractionButtonInfo.PresetTalentItem[];
     if(items!=null){
      var visible=new List<QuickbarSlotState>(items.Length);
      for(int i=0;i<items.Length;i++){
       var item=items[i];
       if(item==null)continue;
       CharDBInfo ch;TalentSkillTable skill;
       string reason=InspectSlot(item,out ch,out skill);
       if(ch==null&&item.CharInvenIndex>0){
        ch=ὣὡὧὡὦὣὣὬὨὪὫ.ὣὢὨὠὦὥὯὢὥὠὪ(item.CharInvenIndex);
        TalentTable t;if(ch!=null)skill=ResolveSkill(ch,out t);
       }
       var goMain=fieldItemMain==null?null:fieldItemMain.GetValue(item) as GameObject;
       bool active=goMain!=null&&goMain.activeInHierarchy&&fieldItemRegist!=null&&(bool)fieldItemRegist.GetValue(item)&&item.CharInvenIndex>0;
       visible.Add(new QuickbarSlotState{
        Slot=item.SaveIndex>0?item.SaveIndex:i+1,
        Character=item.CharInvenIndex,
        Group=skill==null?0:skill.GroupId,
        Kind=skill==null?0:skill.ClassType,
        SkillId=skill==null?0:skill.Id,
        Catalyst=skill==null?0:skill.CatalystValue,
        Level=ch==null?0:ch.TalentLevel,
        Value0=ValueAt(skill,0),
        Value1=ValueAt(skill,1),
        Active=active,
        Ready=reason.Length==0,
        Reason=reason
       });
      }
      state.VisibleSlots=visible.ToArray();
     }
    }
    if(state.LocalDbLoaded){
     var pages=new List<QuickbarPresetPageState>(3);
     for(int p=1;p<=3;p++){
      var dtos=ClientLocalInfo.GetPresetDTOList(p,0,EPresetContents.TalentSkill,null);
      var entries=new List<QuickbarSlotEntry>();
      if(dtos!=null){
       foreach(var dto in dtos){
        if(dto==null||dto.SaveIndex<1||dto.SaveIndex>5||dto.CharInvenIndex<=0)continue;
        var ch=ὣὡὧὡὦὣὣὬὨὪὫ.ὣὢὨὠὦὥὯὢὥὠὪ(dto.CharInvenIndex);
        TalentTable talent;var skill=ResolveSkill(ch,out talent);
        entries.Add(new QuickbarSlotEntry{
         Slot=dto.SaveIndex,
         Character=dto.CharInvenIndex,
         Group=skill==null?0:skill.GroupId,
         Kind=skill==null?dto.ClassType:skill.ClassType,
         SkillId=skill==null?0:skill.Id,
         Catalyst=skill==null?0:skill.CatalystValue,
         Level=ch==null?0:ch.TalentLevel,
         TypeOrder=dto.TypeOrder,
         Value0=ValueAt(skill,0),
         Value1=ValueAt(skill,1)
        });
       }
      }
      pages.Add(new QuickbarPresetPageState{Page=p,Entries=entries.ToArray()});
     }
     state.Pages=pages.ToArray();
    }
    var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
    int packId=field!=null&&field.ὮὬὬὮὠὮὪὠὧὩὪ!=null?field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId:0;
    var candidates=new List<QuickbarTalentCandidate>();
    var chars=ὣὡὧὡὦὣὣὬὨὪὫ.ὨὯὯὪὢὯὡὪὡὫὯ;
    if(chars!=null){
     foreach(var ch in chars){
      if(ch==null||ch.InvenIndex<=0||ch.Temporary)continue;
      TalentTable talent;var skill=ResolveSkill(ch,out talent);
      if(skill==null||!LiveProtocol.FieldTalentClass(skill.ClassType))continue;
      bool banPack=packId>0&&talent!=null&&talent.BanPackId!=null&&talent.BanPackId.Contains(packId);
      bool restricted=ch.Hp<=0||ὢὭὤὣὠὦὥὠὢὣὩ.ὬὧὣὮὧὣὭὩὪὪὬ(ch)||banPack;
      candidates.Add(new QuickbarTalentCandidate{
       Character=ch.InvenIndex,
       Group=skill.GroupId,
       Kind=skill.ClassType,
       SkillId=skill.Id,
       Catalyst=skill.CatalystValue,
       Level=ch.TalentLevel,
       Value0=ValueAt(skill,0),
       Value1=ValueAt(skill,1),
       Restricted=restricted
      });
     }
    }
    state.Candidates=candidates.ToArray();
   }catch(Exception ex){
    state.Available=false;
    state.Gate="quickbar_capture_error:"+ex.GetType().Name;
   }
   return state;
  }

  internal static long SlotCatalystCost(Command c,GameFieldDefaultUI ui){
   var interaction=GetInteraction(ui);
   if(interaction==null)throw new InvalidOperationException("Quickbar interaction unavailable");
   var items=fieldPresetItems==null?null:fieldPresetItems.GetValue(interaction) as InteractionButtonInfo.PresetTalentItem[];
   if(items==null||c.Value<1||c.Value>items.Length)throw new InvalidOperationException("Quickbar slot out of range");
   var item=items[c.Value-1];
   if(item==null||item.CharInvenIndex<=0||item.CharInvenIndex!=c.Items[1])throw new InvalidOperationException("Quickbar slot character mismatch");
   var ch=ὣὡὧὡὦὣὣὬὨὪὫ.ὣὢὨὠὦὥὯὢὥὠὪ(item.CharInvenIndex);
   if(ch==null)throw new InvalidOperationException("Quickbar character missing");
   TalentTable talent;var skill=ResolveSkill(ch,out talent);
   if(skill==null||skill.ClassType!=c.Items[0])throw new InvalidOperationException("Quickbar skill mismatch");
   return skill.CatalystValue;
  }

  internal static string TalentGate(Command c,GameFieldDefaultUI ui){
   try{
    if(ui==null||!ui.gameObject.activeInHierarchy)return "talent_reject:field_unavailable";
    var packMgr=Singleton<PackManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
    if(packMgr!=null&&packMgr.IsUsingOnlyCharTemp())return "talent_reject:temp_pack_only";
    var interaction=GetInteraction(ui);
    if(interaction==null||!interaction.gameObject.activeInHierarchy)return "talent_reject:quickbar_unavailable";
    int expectedKind=(int)c.Items[0];
    long expectedChar=c.Items[1];
    string mg=ManagerGate(expectedKind);
    if(mg.Length>0)return mg;
    var items=fieldPresetItems==null?null:fieldPresetItems.GetValue(interaction) as InteractionButtonInfo.PresetTalentItem[];
    if(items==null||c.Value<1||c.Value>items.Length)return "talent_reject:slot_missing";
    var item=items[c.Value-1];
    CharDBInfo ch;TalentSkillTable skill;
    string reason=InspectSlot(item,out ch,out skill);
    if(reason.Length>0)return (reason=="cooldown"?"talent_wait:":"talent_reject:")+reason;
    if(item.CharInvenIndex!=expectedChar||skill.ClassType!=expectedKind)return "talent_reject:slot_changed";
    return "";
   }catch(Exception ex){return "talent_reject:unreadable_gate:"+ex.GetType().Name;}
  }

  static void ClearPage(int page){
   var existing=ClientLocalInfo.GetPresetDTOList(page,0,EPresetContents.TalentSkill,null);
   if(existing!=null){
    for(int i=0;i<existing.Count;i++){
     var dto=existing[i];
     if(dto!=null)ClientLocalInfo.RemovePresetItem(page,dto.CharInvenIndex,0,EPresetContents.TalentSkill,false);
    }
   }
   // Pure in-memory clear on _presetInfoDic (never writes to SQLite Preset DB).
   if(fieldPresetDic!=null){
    var dic=fieldPresetDic.GetValue(null) as Dictionary<int,List<ClientLocalPresetDTO>>;
    List<ClientLocalPresetDTO> list;
    if(dic!=null&&dic.TryGetValue(page,out list)&&list!=null){
     list.RemoveAll(x=>x==null||(x.PackId==0&&x.ContentsType==(int)EPresetContents.TalentSkill));
    }
   }
  }

  static BackupEntry[] SnapshotPage(int page){
   var dtos=ClientLocalInfo.GetPresetDTOList(page,0,EPresetContents.TalentSkill,null);
   if(dtos==null||dtos.Count==0)return new BackupEntry[0];
   return dtos.Where(x=>x!=null&&x.SaveIndex>=1&&x.SaveIndex<=5&&x.CharInvenIndex>0)
    .Select(x=>new BackupEntry{Slot=x.SaveIndex,Character=x.CharInvenIndex,TypeOrder=x.TypeOrder,ClassType=x.ClassType}).ToArray();
  }

  internal static void SelectPage(GameFieldDefaultUI ui,int page){
   var interaction=GetInteraction(ui);
   if(interaction==null)throw new InvalidOperationException("Quickbar unavailable");
   var btn=PageButton(interaction,page);
   var go=btn==null||fieldBtnMain==null?null:fieldBtnMain.GetValue(btn) as GameObject;
   if(go==null||!go.activeInHierarchy)throw new InvalidOperationException("Quickbar preset button unavailable");
   if(!interaction.OnClick(go))throw new InvalidOperationException("Quickbar page switch rejected");
  }

  internal static void ApplyPreset(GameFieldDefaultUI ui,string accountKey,int page,long[] slots){
   if(!LocalDbLoaded())throw new InvalidOperationException("Local preset DB not loaded");
   var packMgr=Singleton<PackManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
   if(packMgr!=null&&packMgr.IsUsingOnlyCharTemp())throw new InvalidOperationException("Temporary pack cannot edit quickbar preset");
   var interaction=GetInteraction(ui);
   if(interaction==null)throw new InvalidOperationException("Quickbar unavailable");
   if(pendingBackup==null||pendingBackup.AccountKey!=accountKey){
    int activePage=DetectActivePage(interaction);
    pendingBackup=new InProcessBackup{
     AccountKey=accountKey??"",
     Page=page,
     ActivePage=activePage>=1&&activePage<=3?activePage:1,
     Entries=SnapshotPage(page)
    };
   }
   ClearPage(page);
   for(int i=0;i<slots.Length;i++){
    long inven=slots[i];
    if(inven<=0)continue;
    if(ὣὡὧὡὦὣὣὬὨὪὫ.ὣὢὨὠὦὥὯὢὥὠὪ(inven)==null)continue;
    ClientLocalInfo.AddPresetItems(page,inven,0,i+1,false);
   }
   var btn=PageButton(interaction,page);
   var go=btn==null||fieldBtnMain==null?null:fieldBtnMain.GetValue(btn) as GameObject;
   if(go!=null&&go.activeInHierarchy)interaction.OnClick(go);
   interaction.RefreshPresetTalent();
  }

  static void RestoreCore(GameFieldDefaultUI ui,int page,int activePage,BackupEntry[] entries){
   if(!LocalDbLoaded())return;
   ClearPage(page);
   if(entries!=null){
    for(int i=0;i<entries.Length;i++){
     var e=entries[i];
     if(e==null||e.Slot<1||e.Slot>5||e.Character<=0)continue;
     if(ὣὡὧὡὦὣὣὬὨὪὫ.ὣὢὨὠὦὥὯὢὥὠὪ(e.Character)==null)continue;
     ClientLocalInfo.AddPresetItem(page,e.Character,0,e.Slot,e.TypeOrder,e.ClassType,EPresetContents.TalentSkill,false,false,false);
    }
   }
   var interaction=GetInteraction(ui);
   if(interaction!=null){
    if(activePage>=1&&activePage<=3){
     var btn=PageButton(interaction,activePage);
     var go=btn==null||fieldBtnMain==null?null:fieldBtnMain.GetValue(btn) as GameObject;
     if(go!=null&&go.activeInHierarchy)interaction.OnClick(go);
    }
    interaction.RefreshPresetTalent();
   }
  }

  internal static void RestorePreset(GameFieldDefaultUI ui,int encodedValue,long[] flatItems){
   int page=(encodedValue>>4)&0xF;
   int activePage=encodedValue&0xF;
   var entries=new List<BackupEntry>(flatItems.Length/4);
   for(int i=0;i+3<flatItems.Length;i+=4){
    entries.Add(new BackupEntry{
     Slot=(int)flatItems[i],
     Character=flatItems[i+1],
     TypeOrder=(int)flatItems[i+2],
     ClassType=(int)flatItems[i+3]
    });
   }
   RestoreCore(ui,page,activePage,entries.ToArray());
   pendingBackup=null;
  }

  // Automatic fallback restore when paused, stopped, handed off or unloaded.
  internal static void RestoreIfPending(Frame current){
   var backup=pendingBackup;
   if(backup==null)return;
   if(current!=null&&!string.IsNullOrEmpty(current.AccountKey)&&!string.IsNullOrEmpty(backup.AccountKey)&&current.AccountKey!=backup.AccountKey){
    // Account changed; never overwrite a different account's local preset DB.
    // The disk-persisted backup keyed by AccountKey will restore on next login.
    pendingBackup=null;
    return;
   }
   try{
    if(!LocalDbLoaded())return;
    RestoreCore(ActiveFieldUi(),backup.Page,backup.ActivePage,backup.Entries);
    pendingBackup=null;
   }catch{}
  }

  internal static void ExecuteSlot(GameFieldDefaultUI ui,int slot,int expectedKind,long expectedChar){
   var interaction=GetInteraction(ui);
   if(interaction==null)throw new InvalidOperationException("Quickbar unavailable");
   var items=fieldPresetItems==null?null:fieldPresetItems.GetValue(interaction) as InteractionButtonInfo.PresetTalentItem[];
   if(items==null||slot<1||slot>items.Length)throw new InvalidOperationException("Quickbar slot out of range");
   var item=items[slot-1];
   CharDBInfo ch;TalentSkillTable skill;
   string reason=InspectSlot(item,out ch,out skill);
   if(reason.Length>0)throw new InvalidOperationException("Quickbar slot unavailable: "+reason);
   if(item.CharInvenIndex!=expectedChar||skill.ClassType!=expectedKind)throw new InvalidOperationException("Quickbar slot changed before click");
   var goMain=fieldItemMain.GetValue(item) as GameObject;
   if(goMain==null||!goMain.activeInHierarchy)throw new InvalidOperationException("Quickbar slot button hidden");
   if(!interaction.OnClick(goMain))throw new InvalidOperationException("Quickbar slot click rejected by game");
  }
 }
}
