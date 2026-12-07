using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.UI;
namespace BD2Daily.Live {
 internal static class NoticeNative {
  const BindingFlags DeclaredFlags=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly;
  static readonly FieldInfo messageOkField=typeof(MessagePopupUI).GetField("_buttonOK",DeclaredFlags);
  static readonly FieldInfo messageCancelField=typeof(MessagePopupUI).GetField("_buttonCancel",DeclaredFlags);
  static readonly FieldInfo messageCurrencyLayoutField=typeof(MessagePopupUI).GetField("_currencyLayout",DeclaredFlags);
  static readonly FieldInfo[] messageDelegateFields=typeof(MessagePopupUI).GetFields(DeclaredFlags).Where(f=>typeof(Delegate).IsAssignableFrom(f.FieldType)).ToArray();
  private static object Field(object obj,string name){
   for(var t=obj.GetType();t!=null;t=t.BaseType){var f=t.GetField(name,DeclaredFlags);if(f!=null)return f.GetValue(obj);}return null;
  }
  private static Component Owner(UIBase ui){
   if(ui.GetType().Name=="PackagePopupUI"){
    var offers=ui.GetComponentsInChildren<PackageUIPrefabBase>().Where(c=>c!=null&&c.gameObject.activeInHierarchy).ToArray();
    return offers.Length==1?offers[0]:null;
   }
   if(ui.GetType().Name!="NewsPopupEventUI")return ui;
   var children=ui.GetComponentsInChildren<MonoBehaviour>().Where(c=>c!=null&&c.gameObject.activeInHierarchy&&c.GetType().Name=="NewsPopupEventUIPrefab").ToArray();
   return children.Length==1?children[0]:null;
  }
  // Countdown / Mega Sale packages open a MessagePopupUI whose sole callback
  // closes the owning PackagePopupUI when OK is clicked. Verify the exact
  // callback target and IL (UIBase.CloseUI only), never localized text.
  private static bool IsPackageCloseOnlyCallback(Delegate callback){
   if(callback==null)return false;
   var list=callback.GetInvocationList();
   if(list.Length!=1)return false;
   var d=list[0];
   var pkg=d.Target as PackagePopupUI;
   if(pkg==null||!pkg.gameObject.activeInHierarchy)return false;
   var method=d.Method;
   if(method==null||method.DeclaringType!=typeof(PackagePopupUI)||method.ReturnType!=typeof(void))return false;
   var ps=method.GetParameters();
   if(ps.Length!=2||ps[0].ParameterType!=typeof(bool)||ps[1].ParameterType!=typeof(MessagePopupUI))return false;
   var body=method.GetMethodBody();
   var il=body==null?null:body.GetILAsByteArray();
   if(il==null)return false;
   int callTokenOffset;
   if(il.Length==11&&il[0]==0x03&&il[1]==0x2d&&il[2]==0x01&&il[3]==0x2a&&il[4]==0x02&&il[5]==0x6f&&il[10]==0x2a)
    callTokenOffset=6;
   else if(il.Length==10&&il[0]==0x03&&il[1]==0x2c&&il[2]==0x06&&il[3]==0x02&&il[4]==0x6f&&il[9]==0x2a)
    callTokenOffset=5;
   else return false;
   var target=method.Module.ResolveMethod(BitConverter.ToInt32(il,callTokenOffset));
   return target!=null&&target.DeclaringType==typeof(UIBase)&&target.Name=="CloseUI"&&target.GetParameters().Length==0;
  }
  internal static string PackageCloseContext(UIBase ui){
   try{
    if(!(ui is MessagePopupUI))return "";
    var currencyLayout=messageCurrencyLayoutField==null?null:messageCurrencyLayoutField.GetValue(ui) as GameObject;
    if(currencyLayout!=null&&currencyLayout.activeInHierarchy)return "";
    var ok=messageOkField==null?null:messageOkField.GetValue(ui) as Button;
    var cancel=messageCancelField==null?null:messageCancelField.GetValue(ui) as Button;
    if(ok==null||!ok.gameObject.activeInHierarchy||cancel==null||!cancel.gameObject.activeInHierarchy)return "";
    var callbacks=new List<Delegate>(messageDelegateFields.Length);
    for(int i=0;i<messageDelegateFields.Length;i++){var d=messageDelegateFields[i].GetValue(ui) as Delegate;if(d!=null)callbacks.Add(d);}
    if(callbacks.Count!=1||!IsPackageCloseOnlyCallback(callbacks[0]))return "";
    return "package_close_confirm";
   }catch{return "";}
  }
  internal static void ConfirmPackageClose(UIBase ui){
   if(PackageCloseContext(ui)!="package_close_confirm")throw new InvalidOperationException("Package close confirmation changed; no input sent");
   var button=messageOkField.GetValue(ui) as Button;
   if(button==null||!button.gameObject.activeInHierarchy||!button.interactable)throw new InvalidOperationException("Package close confirmation is not ready");
   ui.OnClickUI(button.gameObject);
  }
  internal static string Observe(UIBase ui){
   if(!LivePolicy.SuppressibleNotice(ui.GetType().Name))return "none";
   var owner=Owner(ui);if(owner==null)return "loading";
   var button=Field(owner,"_goBtnSkip") as GameObject;
   var on=Field(owner,"_goSkipEnable") as GameObject;var off=Field(owner,"_goSkipDisable") as GameObject;
   var label=Field(owner,"_textSkip") as TMPro.TMP_Text;
   if(button==null||on==null||off==null||label==null)return owner is PackageUIPrefabBase?"hidden":"loading";
   if(!button.activeInHierarchy)return "hidden";
   if(!Regex.IsMatch(label.text??"",@"(?<![0-9])7(?![0-9])"))return "other_period";
   if(on.activeSelf==off.activeSelf)return "loading";
   return on.activeSelf?"checked":"unchecked";
  }
  internal static void Select(UIBase ui){
   string state=Observe(ui);
   if(state=="checked")return; // Idempotent: never toggle a checked box off.
   if(state!="unchecked")throw new InvalidOperationException("Seven-day notice checkbox is not ready");
   var owner=Owner(ui);var button=(GameObject)Field(owner,"_goBtnSkip");
   var click=owner.GetType().GetMethod("OnClickUI",BindingFlags.Instance|BindingFlags.Public,null,new[]{typeof(GameObject)},null);
   if(click==null)throw new InvalidOperationException("Native notice click unavailable");
   click.Invoke(owner,new object[]{button});
   if(Observe(ui)!="checked")throw new InvalidOperationException("Native notice checkbox did not become checked");
  }
 }
}
