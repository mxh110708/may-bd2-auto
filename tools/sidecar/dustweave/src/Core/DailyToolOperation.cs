using System.Text.Json;
using System.Text.Json.Nodes;
namespace Dustweave;

/// <summary>The host owns the control lease and authenticates the game. Private
/// plugins implement only their declared operations inside the current module.</summary>
public static class DailyToolOperation
{
    public static async Task<JsonObject> RunAsync(string root,IGameHost host,GameInstance game,DailySnapshot expected,string plugin,string operation,JsonObject? payload,CancellationToken token,IDailyCommandMailbox? mailbox=null)
    {
        string live=Path.Combine(root,"live"),id=Guid.NewGuid().ToString("N");
        if(string.IsNullOrEmpty(expected.AccountKey)||string.IsNullOrEmpty(expected.PlayerKey))
            throw new IOException("plugins.tool_identity");
        JsonObject? ReadLive(string name)
        {
            if(mailbox==null)return DailyJson.TryRead<JsonObject>(Path.Combine(live,name));
            var bytes=mailbox.Read("live",name);
            if(bytes==null||bytes.Length==0)return null;
            try{return JsonNode.Parse(bytes) as JsonObject;}
            catch(JsonException){return null;}
        }
        string instance="";
        var readyUntil=DateTime.UtcNow.AddSeconds(5);
        while(true)
        {
            token.ThrowIfCancellationRequested();
            if(!host.IsRunning(game))throw new IOException("plugins.tool_identity");
            var frame=ReadLive("snapshot.json");
            if(frame!=null)
            {
                string frameInstance=frame["Instance"]?.GetValue<string>()??"";
                string frameAccount=frame["AccountKey"]?.GetValue<string>()??"";
                string framePlayer=frame["PlayerKey"]?.GetValue<string>()??"";
                int framePid=frame["ProcessId"]?.GetValue<int>()??0;
                long frameStart=frame["ProcessStartTicks"]?.GetValue<long>()??0;
                long frameAt=frame["AtUtcTicks"]?.GetValue<long>()??0;
                if((framePid>0&&framePid!=game.ProcessId)||(frameStart>0&&frameStart!=game.StartTicks)||
                   (!string.IsNullOrEmpty(frameAccount)&&frameAccount!=expected.AccountKey)||
                   (!string.IsNullOrEmpty(framePlayer)&&framePlayer!=expected.PlayerKey))
                    throw new IOException("plugins.tool_identity");
                if(frameInstance.Length>0&&frameAccount==expected.AccountKey&&framePlayer==expected.PlayerKey&&
                   framePid==game.ProcessId&&frameStart==game.StartTicks&&frameAt>=DateTime.UtcNow.AddSeconds(-3).Ticks)
                {
                    instance=frameInstance;
                    break;
                }
            }
            if(DateTime.UtcNow>=readyUntil)throw new IOException("plugins.tool_identity");
            await Task.Delay(80,token);
        }
        token.ThrowIfCancellationRequested();
        var request=new{Id=id,PluginId=plugin,Operation=operation,Payload=payload?.ToJsonString()??"{}",AccountKey=expected.AccountKey,PlayerKey=expected.PlayerKey,Instance=instance,ProcessId=game.ProcessId,ProcessStartTicks=game.StartTicks,ExpiresUtcTicks=DateTime.UtcNow.AddSeconds(75).Ticks};
        if(mailbox!=null)
        {
            mailbox.Acquire("live");
            mailbox.Write("live","plugin-tool-request.json",JsonSerializer.SerializeToUtf8Bytes(request,DailyJson.Options));
        }
        else
        {
            DailyJson.Write(Path.Combine(live,"plugin-tool-request.json"),request);
        }
        // Once sent, retain the lease until a receipt or the bounded deadline.
        // Cancellation must not enable another save while this one may settle.
        var until=DateTime.UtcNow.AddSeconds(75);
        while(DateTime.UtcNow<until)
        {
            if(!host.IsRunning(game))throw new IOException("plugins.tool_identity");
            var response=ReadLive("plugin-tool-response.json");
            if(response?["Id"]?.GetValue<string>()==id&&response["Complete"]?.GetValue<bool>()==true)
            {
                var now=host.ReadSnapshot(game);
                if(response["Instance"]?.GetValue<string>()!=instance||
                   !string.IsNullOrEmpty(now?.AccountKey)&&now.AccountKey!=expected.AccountKey||
                   !string.IsNullOrEmpty(now?.PlayerKey)&&now.PlayerKey!=expected.PlayerKey)throw new IOException("plugins.tool_identity");
                if(string.IsNullOrEmpty(now?.AccountKey)||string.IsNullOrEmpty(now?.PlayerKey)){await Task.Delay(80);continue;}
                string error=response["Error"]?.GetValue<string>()??"";if(error.Length>0)throw new IOException(error);
                var result=JsonNode.Parse(response["Result"]!.GetValue<string>())!.AsObject();
                if(result["backup"] is JsonObject backup)
                {
                    if(!DailyPlugin.ValidId(plugin))throw new IOException("plugins.tool_request_invalid");
                    DailyJson.Write(Path.Combine(root,"tool-plugins","backups",plugin,id+".json"),new {atUtc=DateTimeOffset.UtcNow,account=DailyIdentity.Hash(expected.AccountKey+"|"+expected.PlayerKey),operation,backup});
                }
                return result;
            }
            await Task.Delay(40);
        }
        throw new TimeoutException("插件操作未取得回执；请重新读取当前状态，再决定是否重试。未自动重复提交。");
    }
}
