using System;
using System.Linq;
using System.Reflection;
using UnityEngine;
namespace BD2Daily.Live {
 internal static class StoryNative {
  const BindingFlags PrivateInst=BindingFlags.Instance|BindingFlags.NonPublic;
  static readonly Surface[] EmptySurfaces=new Surface[0];
  static readonly FieldInfo popupPurposeField=typeof(StoryPopupUI).GetField("ὤὭὦὫὬὩὨὢὦὨὦ",PrivateInst);
  static readonly FieldInfo skipButtonField=typeof(StorySkipUI).GetField("_objSkipButton",PrivateInst);
  static readonly FieldInfo skipCanvasField=typeof(StorySkipUI).GetField("_canvas",PrivateInst);
  static readonly FieldInfo skipBusyField=typeof(StorySkipUI).GetField("ὦὢὠὪὮὮὣὩὡὤὮ",PrivateInst);
  static readonly FieldInfo skipReadyField=typeof(StorySkipUI).GetField("ὫὯὨὢὯὬὪὥὨὨὧ",PrivateInst);
  static readonly FieldInfo balloonSkipUiField=typeof(BalloonScriptUI).GetField("_skipUI",PrivateInst);
  static readonly FieldInfo balloonBusyField=typeof(BalloonScriptUI).GetField("ὧὥὧὫὭὢὠὥὦὫὧ",PrivateInst);
  static readonly FieldInfo scriptType1Field=typeof(ScriptUI).GetField("_type1",PrivateInst);
  static readonly FieldInfo scriptTouchField=typeof(ScriptUI).GetField("_objButtonTouch",PrivateInst);
  static FieldInfo scriptType1StartField;
  static object Field(object u,string name){return u.GetType().GetField(name,PrivateInst).GetValue(u);}
  static GameObject ScriptStartButton(ScriptUI u){
   var type1=scriptType1Field.GetValue(u);
   if(scriptType1StartField==null&&type1!=null)scriptType1StartField=type1.GetType().GetField("_buttonStart",PrivateInst);
   return (GameObject)scriptType1StartField.GetValue(type1);
  }
  internal static string PopupContext(UIBase u){
   var p=u as StoryPopupUI;if(p==null)return "";
   return popupPurposeField.GetValue(p).ToString()=="PurposeOfSkip"?"story_skip":"story_replay";
  }
  internal static Surface[] Observe(System.Collections.Generic.Dictionary<int,string> paths=null){
   System.Collections.Generic.List<Surface> list=null;
   foreach(var obj in Bridge.Find(typeof(StorySkipUI))){
    var u=obj as StorySkipUI;
    if(u==null||!u.gameObject.activeInHierarchy||!u.ὢὪὯὧὠὥὬὪὪὮὤ)continue;
    var button=(GameObject)skipButtonField.GetValue(u);var canvas=(Canvas)skipCanvasField.GetValue(u);
    bool ready=!(bool)skipBusyField.GetValue(u)&&(bool)skipReadyField.GetValue(u);
    // BalloonScriptUI ignores skip while its entrance coroutine is still busy.
    foreach(var bObj in Bridge.Find(typeof(BalloonScriptUI))){
     var b=bObj as BalloonScriptUI;
     if(b!=null&&b.gameObject.activeInHierarchy&&object.ReferenceEquals(balloonSkipUiField.GetValue(b),u)){
      if((bool)balloonBusyField.GetValue(b))ready=false;
      break;
     }
    }
    if(list==null)list=new System.Collections.Generic.List<Surface>(2);
    list.Add(LiveProtocol.StoryToolbar(u.GetInstanceID(),paths!=null?Bridge.PathOf(u.transform,paths):Bridge.PathOf(u.transform),canvas.sortingOrder,ready,
     new[]{new Target{Id=button.GetInstanceID(),Field="_objSkipButton",Enabled=ready&&button.activeInHierarchy}}));
   }
   return list==null?EmptySurfaces:list.ToArray();
  }
  internal static Surface[] ObserveScripts(System.Collections.Generic.Dictionary<int,string> paths=null){
   System.Collections.Generic.List<Surface> list=null;
   foreach(var obj in Bridge.Find(typeof(ScriptUI))){
    var u=obj as ScriptUI;
    if(u==null||!u.gameObject.activeInHierarchy)continue;
    var start=ScriptStartButton(u);var touch=(GameObject)scriptTouchField.GetValue(u);
    bool ready=!u.ὧὡὥὢὣὫὪὮὮὦὢ&&((u.ὠὦὡὢὬὭὥὧὧὩὡ.IsActive&&u.ὠὦὡὢὬὭὥὧὧὩὡ.IsTouch)||(u.ὤὭὡὦὧὯὣὯὯὯὫ.IsActive&&u.ὤὭὡὦὧὯὣὯὯὯὫ.IsTouch));
    var targets=new[]{new Target{Id=start.GetInstanceID(),Field="_buttonStart",Enabled=start.activeInHierarchy},new Target{Id=touch.GetInstanceID(),Field="_objButtonTouch",Enabled=ready&&touch.activeInHierarchy}};
    if(list==null)list=new System.Collections.Generic.List<Surface>(2);
    list.Add(new Surface{Id=u.GetInstanceID(),Type="ScriptUI",NativeContext="story_dialogue",Path=paths!=null?Bridge.PathOf(u.transform,paths):Bridge.PathOf(u.transform),Popup=false,Order=850,InputReady=targets[0].Enabled||targets[1].Enabled,Targets=targets,
     Text=u.GetComponentsInChildren<TMPro.TMP_Text>().Where(t=>t!=null&&t.isActiveAndEnabled).Select(t=>t.text).Take(12).ToArray()});
   }
   return list==null?EmptySurfaces:list.ToArray();
  }
  internal static void Advance(Command c){
   var s=ObserveScripts().Single(x=>x.Id==c.SurfaceId);var target=s.Targets.FirstOrDefault(t=>t.Enabled);
   if(!s.InputReady||target==null)throw new InvalidOperationException("Story dialogue not ready");
   var u=Bridge.Find(typeof(ScriptUI)).Cast<ScriptUI>().Single(x=>x.GetInstanceID()==c.SurfaceId);
   var button=target.Field=="_buttonStart"?(GameObject)Field(Field(u,"_type1"),"_buttonStart"):(GameObject)Field(u,"_objButtonTouch");
   u.OnClickUI(button);
  }
  internal static void Skip(Command c){
   var s=Observe().Single(x=>x.Id==c.SurfaceId);
   if(!s.InputReady||!s.Targets.Any(t=>t.Field=="_objSkipButton"&&t.Enabled))throw new InvalidOperationException("Story skip not ready");
   Bridge.Find(typeof(StorySkipUI)).Cast<StorySkipUI>().Single(x=>x.GetInstanceID()==c.SurfaceId).OnClickStorySkip();
  }
 }
}
