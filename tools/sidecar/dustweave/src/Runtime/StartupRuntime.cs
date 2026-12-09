using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEngine;
namespace BD2Daily.Runtime {
 internal sealed class StartupRuntime {
  private int attemptedTitle,attemptedDownload,downloadTitle;private string action="";
  private readonly Dictionary<string,FieldInfo> fields=new Dictionary<string,FieldInfo>(StringComparer.Ordinal);
  private readonly Dictionary<string,MethodInfo> methods=new Dictionary<string,MethodInfo>(StringComparer.Ordinal);
  private long lastUiScanMono;
  private string lastUiScanScene="",lastTitleCheckScene="";
  private bool lastScanLoading,lastTitleVisible;
  private UIBase[] cachedActiveSurfaces;
  private readonly List<UIBase> activeBuffer=new List<UIBase>(32);
  private readonly List<UIBase> surfaceBuffer=new List<UIBase>(32);
  internal UIBase[] LastActiveSurfaces;
  private FieldInfo FieldInfo(string role){FieldInfo info;if(!fields.TryGetValue(role,out info))fields[role]=info=(FieldInfo)StartupBindings.Get(role);return info;}
  private MethodInfo MethodInfo(string role){MethodInfo info;if(!methods.TryGetValue(role,out info))methods[role]=info=(MethodInfo)StartupBindings.Get(role);return info;}
  private object Field(string role,object obj){return FieldInfo(role).GetValue(obj);}
  private object Read(string role,object obj=null){return MethodInfo(role).Invoke(obj,null);}
  private static bool IsGameplayScene(string scene){return !string.IsNullOrEmpty(scene)&&scene!="Splash"&&scene!="ReGame";}
  internal void Tick(DailySnapshot s,bool allowActions=true,long monoNow=0,bool urgentUi=false){
   LastActiveSurfaces=null;
   var t=new StartupObservation{Supported=StartupBindings.Supported,Action=action};s.Startup=t;
   if(!t.Supported){t.BlockReason="本机启动页接口未匹配，请手动点击 TOUCH TO START";return;}
   try{
    var app=(AppManager)Read("Services.App");
    // The closing animator state can outlive its hidden GameObject. Only the
    // live loading surface is a loading signal.
    s.Loading=app.IsActiveUILoading();s.MainMenuReady=false;
    // Global Unity object searches can contend with scene activation. The
    // loading flag is enough here; there is no clickable title during loading.
    if(s.Loading){lastScanLoading=true;lastTitleCheckScene="";cachedActiveSurfaces=null;t.BlockReason="等待游戏加载完成";return;}
    bool steadyGameplay=s.State=="identified"&&IsGameplayScene(s.Scene)&&!lastScanLoading&&!lastTitleVisible&&lastTitleCheckScene==s.Scene;
    bool reuseCached=steadyGameplay&&!urgentUi&&cachedActiveSurfaces!=null&&s.Scene==lastUiScanScene&&monoNow>0&&(monoNow-lastUiScanMono)<TimeSpan.FromSeconds(2).Ticks;
    if(reuseCached){
     activeBuffer.Clear();
     bool hasLoading=false,hasCover=false,hasUpdate=false;int menuCount=0;
     for(int i=0;i<cachedActiveSurfaces.Length;i++){
      var u=cachedActiveSurfaces[i];if(u==null||!u.gameObject.activeInHierarchy)continue;
      activeBuffer.Add(u);
      if(!u.isActiveAndEnabled)continue;
      if(u is LoadingUI)hasLoading=true;
      else if(u is EntranceBackgroundCoverUI)hasCover=true;
      else if(u is UpdateUI)hasUpdate=true;
      else if(u is MenuUI)menuCount++;
     }
     LastActiveSurfaces=activeBuffer.ToArray();
     s.Loading=hasLoading||hasCover&&!hasUpdate;
     s.MainMenuReady=!s.Loading&&menuCount==1;
     lastScanLoading=s.Loading;
     if(s.Loading){t.BlockReason="等待游戏加载完成";return;}
     t.Visible=false;
     return;
    }
    // Empty also hosts room/mail/draw pages. MainMenuReady is diagnostic only;
    // no page-specific state may invalidate a fresh account identity. Observe
    // transition/title surfaces in every scene and even while a tool owns input.
    var allUis=UnityEngine.Object.FindObjectsOfType<UIBase>();
    activeBuffer.Clear();
    surfaceBuffer.Clear();
    bool scanLoading=false,scanCover=false,scanUpdate=false,scanStartupPopup=false;int scanMenuCount=0;
    for(int i=0;i<allUis.Length;i++){
     var u=allUis[i];if(u==null||!u.gameObject.activeInHierarchy)continue;
     activeBuffer.Add(u);
     if(!u.isActiveAndEnabled)continue;
     surfaceBuffer.Add(u);
     if(u is LoadingUI)scanLoading=true;
     else if(u is EntranceBackgroundCoverUI)scanCover=true;
     else if(u is UpdateUI)scanUpdate=true;
     else if(u is MenuUI)scanMenuCount++;
     else if(u is DownloadPopupUI||u is IntroExitPopupUI)scanStartupPopup=true;
    }
    var activeArray=activeBuffer.ToArray();
    LastActiveSurfaces=activeArray;
    cachedActiveSurfaces=activeArray;
    lastUiScanMono=monoNow;
    lastUiScanScene=s.Scene??"";
    var surfaces=surfaceBuffer.ToArray();
    // UpdateUI keeps its entrance cover until the user advances the introduction.
    // It is a presentation background, not a scene transition. The daily module
    // must be allowed to start so its existing navigation can close that page.
    // Real loading still wins; a cover alone remains a transition.
    s.Loading=scanLoading||scanCover&&!scanUpdate;
    s.MainMenuReady=!s.Loading&&scanMenuCount==1;
    lastScanLoading=s.Loading;
    if(s.Loading){lastTitleCheckScene="";t.BlockReason="等待游戏加载完成";return;}
    // IntroUI only exists on startup/re-login scenes. Once confirmed absent for
    // the current steady gameplay scene (with no startup/download popups), skip
    // repeated global FindObjectsOfType<IntroUI>() scans.
    if(steadyGameplay&&!urgentUi&&!scanStartupPopup&&monoNow>0){t.Visible=false;lastTitleVisible=false;return;}
    // IntroUI and IntroMessagePopupUI inherit UIObjectBase, not UIBase.
    // Query their actual types; the ordinary page list cannot contain them.
    var rawTitles=UnityEngine.Object.FindObjectsOfType<IntroUI>();
    var titles=rawTitles.Length==0?rawTitles:rawTitles.Where(u=>u!=null&&u.isActiveAndEnabled&&u.gameObject.activeInHierarchy).ToArray();
    t.Visible=titles.Length>0;
    lastTitleVisible=t.Visible;
    lastTitleCheckScene=!t.Visible&&!scanStartupPopup&&IsGameplayScene(s.Scene)?(s.Scene??""):"";
    if(!allowActions)return;
    if(titles.Length!=1){if(titles.Length>1)t.BlockReason="检测到多个启动页，等待界面稳定";return;}
    var title=titles[0];t.Visible=true;t.TitleInstanceId=title.GetInstanceID();t.Attempted=attemptedTitle==t.TitleInstanceId;
    t.Stage=Field("Title.State",title).ToString();var enter=(GameObject)Field("Title.Enter",title);
    t.Ready=t.Stage=="IntroWorkFinished"&&enter!=null&&enter.activeInHierarchy;
    t.ClickEnabled=(bool)Read("Title.Enabled",title);
    var downloads=surfaces.OfType<DownloadPopupUI>().ToArray();
    DownloadPopupUI download=downloads.Length==1?downloads[0]:null;GameObject downloadButton=null;
    t.DownloadInProgress=downloadTitle==t.TitleInstanceId&&t.Stage=="CheckDownload";
    if(download!=null){
     downloadButton=(GameObject)Field("Download.Button",download);var selectable=downloadButton==null?null:downloadButton.GetComponent<UnityEngine.UI.Selectable>();
     t.DownloadVisible=true;t.DownloadInstanceId=download.GetInstanceID();t.DownloadAttempted=attemptedDownload==t.DownloadInstanceId;
     t.DownloadReady=downloadButton!=null&&downloadButton.activeInHierarchy&&selectable!=null&&selectable.isActiveAndEnabled&&selectable.IsInteractable();
    }
    var modal=surfaces.Where(u=>(bool)Field("UI.Popup",u)).Select(u=>u.GetType().Name).ToList();
    if(UnityEngine.Object.FindObjectsOfType<IntroMessagePopupUI>().Any(u=>u!=null&&u.gameObject.activeInHierarchy))modal.Add("IntroMessagePopupUI");
    if(surfaces.OfType<IntroExitPopupUI>().Any())modal.Add("IntroExitPopupUI");
    if(download!=null)modal.Remove("DownloadPopupUI");
    if(modal.Count>0)t.BlockReason="请先处理启动页弹窗："+string.Join("、",modal.Distinct().ToArray());
    else if(app.IsActiveUILoading())t.BlockReason="等待游戏加载完成";
    if(string.IsNullOrEmpty(s.ErrorCode))s.State=t.Ready?"waiting_start":"starting_game";
    var permit=LocalStorage.Read<StartupPermit>("startup-permit.json");
    string decision=StartupPolicy.Decide(s,permit,DateTime.UtcNow.Ticks);
    if(decision=="wrong_account"){t.BlockReason="启动页账号与目标账号不同，已阻止自动进入";return;}
    if(decision=="click_download"){
     GuildStore.Write(Path.Combine(LocalStorage.Root,"startup","last-download.json"),new StartupRecord{Owner=permit.Owner,AtUtcTicks=DateTime.UtcNow.Ticks,Before=s,Decision=decision});
     if(StartupPolicy.Decide(s,LocalStorage.Read<StartupPermit>("startup-permit.json"),DateTime.UtcNow.Ticks)!="click_download")return;
     attemptedDownload=t.DownloadInstanceId;downloadTitle=t.TitleInstanceId;t.DownloadAttempted=true;t.DownloadInProgress=true;
     action="已开始下载游戏资源，等待下载和解压完成";t.Action=action;
     download.OnClickUI(downloadButton);return;
    }
    if(t.Ready&&downloadTitle==t.TitleInstanceId&&decision!="click_start")t.Action="游戏资源已就绪，等待自动进入";
    if(decision!="click_start")return;
    // A persistent record precedes the ordinary UI event; the title instance is never clicked twice.
    var record=new StartupRecord{Owner=permit.Owner,AtUtcTicks=DateTime.UtcNow.Ticks,Before=s,Decision=decision};
    GuildStore.Write(Path.Combine(LocalStorage.Root,"startup","last-entry.json"),record);
    if(StartupPolicy.Decide(s,LocalStorage.Read<StartupPermit>("startup-permit.json"),DateTime.UtcNow.Ticks)!="click_start")return;
    attemptedTitle=t.TitleInstanceId;t.Attempted=true;action="已点击 TOUCH TO START，等待进入游戏";t.Action=action;
    MethodInfo("Title.Click").Invoke(title,null);
   }catch(Exception e){
    LastActiveSurfaces=null;
    // Startup UI observation is independent of the authenticated account read.
    // Keep any observed title visible, but do not authorize an input from a partial read.
    t.Ready=false;t.ClickEnabled=false;t.DownloadReady=false;
    t.BlockReason="启动页读取／操作异常："+e.GetBaseException().Message;
   }
  }
 }
}
