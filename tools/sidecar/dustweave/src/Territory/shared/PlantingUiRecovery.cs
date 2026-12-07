using System;
namespace BD2Territory
{
 // Bounded pre-payment recovery when the game closes LifeFarmingUIPanel before LifeSeeding is submitted
 // (for example, an adjacent farm group's delayed CircleSectorCollider exit calling HideGroupInteractionButtonWithFarmingUI).
 // Never retries once a planting transaction has been armed or submitted.
 public sealed class PlantingUiRecovery
 {
  public const int MaxRetries=3;
  public static readonly long WindowTicks=TimeSpan.FromSeconds(60).Ticks;
  public static readonly long RetryDelayTicks=TimeSpan.FromMilliseconds(800).Ticks;
  private int closures;private long windowStart,retryUntil;private string lastReason="";
  public int Closures=>closures;
  public string LastReason=>lastReason;
  public bool Waiting(long nowTicks)=>retryUntil>0&&nowTicks<retryUntil;
  public void Reset(){closures=0;windowStart=0;retryUntil=0;lastReason="";}
  public bool RecordClosure(long nowTicks,bool paymentSubmitted,string reason,out int attempt)
  {
   attempt=0;
   if(paymentSubmitted)return false;
   if(closures==0||nowTicks-windowStart>WindowTicks){closures=0;windowStart=nowTicks;}
   closures++;attempt=closures;
   if(closures>MaxRetries){retryUntil=0;lastReason="";return false;}
   retryUntil=nowTicks+RetryDelayTicks;
   lastReason="播种界面已关闭，正在重新核对并重试 · "+attempt+"/"+MaxRetries;
   return true;
  }
 }
}
