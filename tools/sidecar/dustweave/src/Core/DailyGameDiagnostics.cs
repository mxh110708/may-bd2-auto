using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Xml;
using System.Xml.Linq;

namespace Dustweave;

public sealed record DailyGameEventEvidence(string Status, JsonElement? Events = null, string? Error = null);

// Read-only, game-specific evidence. Never search arbitrary game/account directories
// or include memory dumps: those may contain live credentials and unrelated data.
public static class DailyGameDiagnostics
{
    public const string Executable = "BrownDust II.exe";
    static readonly string[] CrashNames = ["Player.log", "Player-prev.log", "error.log", "output_log.txt", "crash.log"];
    public static bool IsSource(string name) => name.StartsWith("game-player-", StringComparison.Ordinal)
        || name.StartsWith("game-crashes-", StringComparison.Ordinal) || name.StartsWith("game-wer-", StringComparison.Ordinal);

    public static void AddSources(Dictionary<string,string> sources, string localData, string suffix)
    {
        string appData = Path.GetDirectoryName(Path.GetFullPath(localData))!;
        sources["game-player-"+suffix] = Path.Combine(appData,"LocalLow","Gamfs","BrownDust II");
        sources["game-crashes-"+suffix] = Path.Combine(localData,"Temp","Gamfs","BrownDust II","Crashes");
        foreach(string kind in new[]{"ReportArchive","ReportQueue"})
            sources["game-wer-"+suffix+"-"+kind] = Path.Combine(localData,"Microsoft","Windows","WER",kind);
    }

    public static void AddMachineSources(Dictionary<string,string> sources)
    {
        string temp=Path.Combine(Path.GetTempPath(),"Gamfs","BrownDust II","Crashes");
        if(!sources.Values.Contains(temp,StringComparer.OrdinalIgnoreCase))sources["game-crashes-temp"] = temp;
        foreach(string kind in new[]{"ReportArchive","ReportQueue"})
            sources["game-wer-machine-"+kind] = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),"Microsoft","Windows","WER",kind);
    }

    public static bool SafePath(string path)
    {
        for(string? part=Path.GetFullPath(path);part!=null;part=Path.GetDirectoryName(part))
            if((File.Exists(part)||Directory.Exists(part))&&(File.GetAttributes(part)&FileAttributes.ReparsePoint)!=0)return false;
        return true;
    }

    public static IReadOnlyList<FileInfo> Collect(string root,string source,CancellationToken token,Action<string> issue)
    {
        var files=new List<FileInfo>();
        var cutoff=DateTime.UtcNow.AddDays(-7);
        var safeDirCache=new Dictionary<string,bool>(StringComparer.OrdinalIgnoreCase);
        bool SafeDir(string dir)
        {
            if(safeDirCache.TryGetValue(dir,out bool cached))return cached;
            bool ok=SafePath(dir);
            safeDirCache[dir]=ok;
            return ok;
        }
        bool SafeLeaf(FileInfo file)
        {
            string? parent=file.DirectoryName;
            if(parent!=null&&!SafeDir(parent))return false;
            return (file.Attributes&FileAttributes.ReparsePoint)==0;
        }
        void Add(string path,bool wer=false)
        {
            token.ThrowIfCancellationRequested();
            try {
                var file=new FileInfo(path);
                if(!file.Exists||file.LastWriteTimeUtc<cutoff)return;
                if(!SafeLeaf(file)){issue("link skipped");return;}
                if(wer){
                    // A report folder name is not proof of which application crashed.
                    using var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);
                    if(stream.Length>1024*1024){issue("WER report exceeds 1 MiB");return;}
                    using var reader=new StreamReader(stream,Encoding.UTF8,true);
                    if(!IsGameReport(reader))return;
                }
                files.Add(file);
            }catch(Exception e)when(e is IOException or UnauthorizedAccessException or System.Security.SecurityException){issue(e.GetType().Name);}
        }
        try {
            token.ThrowIfCancellationRequested();
            if(!SafeDir(root)){issue("link skipped");return files;}
            // GetAttributes reports denied access rather than pretending logs do not exist.
            try{_ = File.GetAttributes(root);}catch(Exception e)when(e is FileNotFoundException or DirectoryNotFoundException){return files;}
            if(source.StartsWith("game-player-",StringComparison.Ordinal)){
                Add(Path.Combine(root,"Player.log"));Add(Path.Combine(root,"Player-prev.log"));return files;
            }
            bool wer=source.StartsWith("game-wer-",StringComparison.Ordinal);
            if(!wer)foreach(string name in CrashNames)Add(Path.Combine(root,name));
            // Both Unity and WER use one directory per report. No recursive machine scan.
            var folders=new DirectoryInfo(root).EnumerateDirectories().Take(4097).ToArray();
            if(folders.Length>4096)issue("report directory scan limit reached");
            foreach(var folder in folders.Take(4096).OrderByDescending(d=>d.LastWriteTimeUtc)){
                token.ThrowIfCancellationRequested();
                if(files.Count>=64){issue("report file limit reached");break;}
                if((folder.Attributes&FileAttributes.ReparsePoint)!=0){issue("link skipped");continue;}
                safeDirCache[folder.FullName]=true;
                if(wer)Add(Path.Combine(folder.FullName,"Report.wer"),true);
                else foreach(string name in CrashNames)Add(Path.Combine(folder.FullName,name));
            }
        }catch(Exception e)when(e is IOException or UnauthorizedAccessException or System.Security.SecurityException){issue(e.GetType().Name);}
        return files;
    }

    static bool IsGameReportLine(ReadOnlySpan<char> line)
    {
        int equals=line.IndexOf('=');if(equals<0)return false;
        var key=line[..equals].Trim();var value=line[(equals+1)..].Trim();
        if(key.Equals("AppName",StringComparison.OrdinalIgnoreCase))return value.Equals(Executable,StringComparison.OrdinalIgnoreCase);
        if(key.Equals("AppPath",StringComparison.OrdinalIgnoreCase))
        {
            int slash=value.LastIndexOfAny('\\','/');
            var fileName=slash>=0?value[(slash+1)..]:value;
            return fileName.Equals(Executable,StringComparison.OrdinalIgnoreCase);
        }
        return false;
    }

    static bool IsGameReport(StreamReader reader)
    {
        string? line;
        while((line=reader.ReadLine())!=null)
            if(IsGameReportLine(line.AsSpan()))return true;
        return false;
    }

    public static bool IsGameReport(string text)
    {
        var span=text.AsSpan();
        while(!span.IsEmpty)
        {
            int nl=span.IndexOf('\n');
            var line=nl>=0?span[..nl]:span;
            if(IsGameReportLine(line))return true;
            if(nl<0)break;
            span=span[(nl+1)..];
        }
        return false;
    }

    // wevtutil is part of Windows. Query only crash/hang events naming this game,
    // with a deadline and cancellation; absence/denied access never prevents export.
    public static async Task<DailyGameEventEvidence> ReadWindowsEvents(CancellationToken token)
    {
        using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(TimeSpan.FromSeconds(10));
        using var process=new Process{StartInfo=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"wevtutil.exe")){
            UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8}};
        string query="*[System[(EventID=1000 or EventID=1001 or EventID=1002) and TimeCreated[timediff(@SystemTime)<=604800000]] and EventData[Data='"+Executable+"']]";
        foreach(string arg in new[]{"qe","Application","/q:"+query,"/f:xml","/e:Events","/rd:true","/c:64"})process.StartInfo.ArgumentList.Add(arg);
        try {
            token.ThrowIfCancellationRequested();process.Start();
            var output=ReadBounded(process.StandardOutput,2*1024*1024,deadline.Token);
            var error=ReadBounded(process.StandardError,16*1024,deadline.Token);
            await Task.WhenAll(output,error,process.WaitForExitAsync(deadline.Token));
            if(process.ExitCode!=0)return new("unavailable",Error:"Windows event query exit code "+process.ExitCode);
            return new("queried",JsonSerializer.Deserialize<JsonElement>(ParseEvents(await output)));
        }catch(OperationCanceledException)when(!token.IsCancellationRequested){return new("unavailable",Error:"Windows event query timed out");}
        catch(Exception e)when(e is IOException or System.ComponentModel.Win32Exception or XmlException or InvalidDataException){return new("unavailable",Error:e.GetType().Name);}
        finally{try{if(process.Id>0&&!process.HasExited)process.Kill();}catch(InvalidOperationException){}catch(System.ComponentModel.Win32Exception){}}
    }

    static async Task<string> ReadBounded(StreamReader reader,int limit,CancellationToken token)
    {
        var text=new StringBuilder();var buffer=new char[4096];int count;
        while((count=await reader.ReadAsync(buffer,token))>0){if(text.Length+count>limit)throw new InvalidDataException("Event output limit");text.Append(buffer,0,count);}
        return text.ToString();
    }

    public static string ParseEvents(string xml)
    {
        if(string.IsNullOrWhiteSpace(xml))return "[]";
        using var reader=XmlReader.Create(new StringReader(xml),new XmlReaderSettings{DtdProcessing=DtdProcessing.Prohibit,XmlResolver=null,MaxCharactersInDocument=2*1024*1024});
        var doc=XDocument.Load(reader);XNamespace ns="http://schemas.microsoft.com/win/2004/08/events/event";
        var entries=doc.Descendants(ns+"Event").Where(e=>e.Element(ns+"EventData")?.Elements(ns+"Data")
            .Any(d=>d.Value.Equals(Executable,StringComparison.OrdinalIgnoreCase))==true).Take(64).Select(e=>new{
                id=e.Element(ns+"System")?.Element(ns+"EventID")?.Value,
                atUtc=(string?)e.Element(ns+"System")?.Element(ns+"TimeCreated")?.Attribute("SystemTime"),
                provider=(string?)e.Element(ns+"System")?.Element(ns+"Provider")?.Attribute("Name"),
                fields=e.Element(ns+"EventData")!.Elements(ns+"Data").Take(64).Select((d,i)=>new{name=(string?)d.Attribute("Name")??"data-"+i,value=d.Value[..Math.Min(d.Value.Length,4096)]})
                    .GroupBy(d=>d.name).ToDictionary(g=>g.Key,g=>g.First().value)});
        return JsonSerializer.Serialize(entries,DailyJson.Options);
    }
}
