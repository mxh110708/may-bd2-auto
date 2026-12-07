using System;
using System.Collections;
using System.Linq;
using System.Reflection;
using UnityEngine;
using UnityEngine.UI;
namespace BD2Daily.Live {
 internal static class UiInteractionReadiness {
  internal static string InputState(bool back,bool click,bool hasAnimation,bool playing,float timeScale,float fixedDelta){
   // Diagnostics only: preserve the native input decision and explain each
   // contributor. In particular, click debounce advances in scaled FixedUpdate.
   return "back="+back+";click="+click+";animation="+hasAnimation+";playing="+playing+
    ";timeScale="+timeScale.ToString(System.Globalization.CultureInfo.InvariantCulture)+
    ";fixedDelta="+fixedDelta.ToString(System.Globalization.CultureInfo.InvariantCulture);
  }
  const BindingFlags Flags=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly;
  static object Field(object value,string name){
   for(var type=value.GetType();type!=null;type=type.BaseType){var field=type.GetField(name,Flags);if(field!=null)return field.GetValue(value);}
   return null;
  }
  internal static void PreparePointer(UIBase owner,GameObject target){
   var hunt=owner as HuntOrAirwayUI;
   if(hunt==null||target==null)return;
   var buttons=Field(hunt,"_crystalButtons") as Array;
   // Native crystal selection compares the current scroll offset with the
   // offset saved by OnPress. Click-only input can be mistaken for a drag.
   // Prepare only this owner's five crystal controls, never other buttons.
   if(buttons!=null&&buttons.Cast<object>().Any(b=>b!=null&&ReferenceEquals(Field(b,"button"),target)))
    hunt.OnPress(target);
  }
  // A scroll's origin item is an authoring template, not a bound mission/item.
  // Active clones can also still belong to the pool or be loading their data.
  internal static bool TargetReady(UIBase owner,GameObject target){
   // This additional binding contract belongs to the tactics mission list.
   // Other native controls reuse the row base with different initialization
   // and ownership rules; retain their existing active/interactable checks.
   if(!(owner is TarosTacticsMissionPopupUI))return true;
   var row=target.GetComponentInParent<LoopScrollItemBase>();
   if(row==null)return true;
   var scroll=Field(row,"_loopScrollRect") as LoopScrollRect;
   return scroll!=null&&scroll.scrollData!=null&&row!=scroll.scrollData._originItem&&
    !row.IsPooled&&row.LoadComplete&&ReferenceEquals(Field(row,"_uiBase"),owner);
  }
  static readonly System.Collections.Generic.HashSet<string> DismissPresentationTypes =
   new System.Collections.Generic.HashSet<string>(StringComparer.Ordinal){
    "PVPClassUpUI","PVPHistoryUI","PVPSeasonRewardPopupUI","PVPSeasonEndPopupUI",
    "PVPAutoHistoryPopupUI","PVPColosseumSeasonRewardPopupUI","PVPColosseumRuleUI",
    "TotalWarNewcordPopupUI","TarosTacticsSeasonFinishUI",
    "EquipmentBatchUpgradeResultPopupUI","EquipmentUpgradeResultPopupUI"
   };
  internal static bool IsDismissPresentation(UIBase ui) =>
   ui != null && DismissPresentationTypes.Contains(ui.GetType().Name);
  // Non-popup rank/season pages (such as PVPClassUpUI) call UIBase.CloseUI(), which
  // silently no-ops when CanCloseUI() is false — including while the previous non-popup
  // UI in the stack (e.g. EquipmentMakingUI) is still playing its hide animation.
  internal static bool CloseReady(UIBase ui){
   if(!IsDismissPresentation(ui))return true;
   try{return ui.CanCloseUI();}catch(Exception){return false;}
  }
  // QuickMenuUI.OnClickUI silently returns while IsLockInput is true or the
  // player's field Animator is still playing a non-GetItem state (such as
  // Stealth expiry refreshing the Animator right after a steal), and CloseUI()
  // silently no-ops while CanCloseUI() is false.
  internal static bool QuickMenuReady(bool canClose,bool inputLocked,bool hasAnimation,bool animationPlaying,bool isGetItem){
   return canClose&&!inputLocked&&hasAnimation&&(!animationPlaying||isGetItem);
  }
  internal static string QuickMenuInputState(bool canClose,bool inputLocked,bool hasAnimation,bool animationPlaying,bool isGetItem){
   return "canClose="+canClose+";lock="+inputLocked+";animation="+hasAnimation+";playing="+animationPlaying+";getItem="+isGetItem;
  }
  internal static bool MissionReady(UIBase ui){
   if(!(ui is TarosTacticsMissionPopupUI))return true;
   try{
    if(!ui.CanCloseUI())return false;
    var scroll=Field(ui,"_scrollMission") as LoopScrollRect;
    var property=ui.GetType().GetProperties(Flags).SingleOrDefault(p=>typeof(IList).IsAssignableFrom(p.PropertyType)&&p.GetIndexParameters().Length==0);
    var data=property==null?null:property.GetValue(ui,null) as IList;
    // Init and every reward callback clear the cells, then AddItem after two
    // FixedUpdates. UIBase's input flag is already true during that gap.
    if(scroll==null||data==null||scroll.totalCount!=data.Count)return false;
    if(data.Count==0)return true;
    var dataType=property.PropertyType.GetGenericArguments().Single();
    var rows=scroll.GetComponentsInChildren<TarosTacticsMissionPopupUIScrollItem>(false)
     .Where(row=>row!=null&&row.gameObject.activeInHierarchy&&scroll.scrollData!=null&&row!=scroll.scrollData._originItem).ToArray();
    if(rows.Length==0)return false;
    foreach(var row in rows){
     if(!TargetReady(ui,row.gameObject))return false;
     var binding=row.GetType().GetFields(Flags).SingleOrDefault(f=>f.FieldType==dataType);
     var item=binding==null?null:binding.GetValue(row);
     // Native mission models are structs copied into the cell by UpdateData.
     // Reflection boxes each copy separately, so reference identity can never
     // match. Compare value models by value; keep identity for reference models.
     if(item==null||!data.Cast<object>().Any(value=>dataType.IsValueType?Equals(value,item):ReferenceEquals(value,item)))return false;
    }
    return true;
   }catch(Exception){return false;}
  }
 }
}
