using System;
using System.IO;
using System.Linq;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Threading;
using System.Xml;

namespace BD2Territory
{
 public sealed class TerritoryJournalLoad<T> where T : class
 {
  public T Value { get; }
  public bool Recovered { get; }
  public string QuarantinedPath { get; }
  public string RecoveryReason { get; }

  public TerritoryJournalLoad(T value, bool recovered, string quarantinedPath, string recoveryReason)
  {
   Value = value;
   Recovered = recovered;
   QuarantinedPath = quarantinedPath ?? "";
   RecoveryReason = recoveryReason ?? "";
  }
 }

 public static class TerritoryJournalStore
 {
  public const int MaxJournalBytes = 2000000;
  public const int MaxQuarantinedFiles = 20;

  public static void WriteBytesDurable(string path, byte[] value)
  {
   if (string.IsNullOrEmpty(path)) throw new ArgumentException("Missing file path", nameof(path));
   if (value == null) throw new ArgumentNullException(nameof(value));
   path = Path.GetFullPath(path);
   var directory = Path.GetDirectoryName(path);
   if (string.IsNullOrEmpty(directory)) throw new ArgumentException("Missing parent directory", nameof(path));
   Directory.CreateDirectory(directory);
   var tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
   try
   {
    using (var stream = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
    {
     stream.Write(value, 0, value.Length);
     stream.Flush(true);
    }
    for (int attempt = 0; ; attempt++)
    {
     try
     {
      if (File.Exists(path)) File.Replace(tmp, path, null, true);
      else File.Move(tmp, path);
      break;
     }
     catch (Exception error) when ((error is IOException || error is UnauthorizedAccessException) && attempt < 2)
     {
      Thread.Sleep(20 * (attempt + 1));
     }
    }
   }
   finally
   {
    try { if (File.Exists(tmp)) File.Delete(tmp); }
    catch (IOException) { }
    catch (UnauthorizedAccessException) { }
   }
  }

  public static void WriteJsonDurable<T>(string path, T value) where T : class
  {
   if (value == null) throw new ArgumentNullException(nameof(value));
   using (var buffer = new MemoryStream())
   {
    new DataContractJsonSerializer(typeof(T)).WriteObject(buffer, value);
    WriteBytesDurable(path, buffer.ToArray());
   }
  }

  public static TerritoryJournalLoad<T> LoadOrRecover<T>(
   string path,
   Func<T> createDefault,
   Func<T, T> validate,
   Action<string> log,
   int maxBytes = MaxJournalBytes) where T : class
  {
   if (string.IsNullOrEmpty(path)) throw new ArgumentException("Missing journal path", nameof(path));
   if (createDefault == null) throw new ArgumentNullException(nameof(createDefault));
   if (validate == null) throw new ArgumentNullException(nameof(validate));
   path = Path.GetFullPath(path);
   if (!File.Exists(path)) return new TerritoryJournalLoad<T>(createDefault(), false, "", "");

   byte[] bytes;
   bool tooLarge = false;
   try
   {
    using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
    {
     if (stream.Length > maxBytes)
     {
      tooLarge = true;
      bytes = new byte[0];
     }
     else
     {
      using (var memory = new MemoryStream((int)stream.Length))
      {
       stream.CopyTo(memory);
       bytes = memory.ToArray();
      }
     }
    }
   }
   catch (FileNotFoundException)
   {
    return new TerritoryJournalLoad<T>(createDefault(), false, "", "");
   }
   catch (DirectoryNotFoundException)
   {
    return new TerritoryJournalLoad<T>(createDefault(), false, "", "");
   }

   string corruptReason = "";
   if (tooLarge)
   {
    corruptReason = "journal file exceeds size limit";
   }
   else if (bytes.Length == 0)
   {
    corruptReason = "empty journal file";
   }
   else
   {
    try
    {
     ValidateCompleteJsonObject(bytes);
     using (var memory = new MemoryStream(bytes, false))
     {
      var parsed = new DataContractJsonSerializer(typeof(T)).ReadObject(memory) as T;
      if (parsed == null) corruptReason = "null JSON payload";
      else return new TerritoryJournalLoad<T>(validate(parsed), false, "", "");
     }
    }
    catch (Exception error) when (IsCorruptionException(error))
    {
     corruptReason = error.GetBaseException().Message;
     if (string.IsNullOrEmpty(corruptReason)) corruptReason = error.GetType().Name;
    }
   }

   var quarantined = QuarantineCorruptFile(path);
   var fresh = createDefault();
   WriteJsonDurable(path, fresh);
   if (log != null)
   {
    var suffix = quarantined.Length > 0 ? "：" + Path.GetFileName(quarantined) : "";
    log("已隔离损坏的领地记录 " + Path.GetFileName(path) + "（" + corruptReason + "），重建后将同步服务器状态" + suffix);
   }
   return new TerritoryJournalLoad<T>(fresh, true, quarantined, corruptReason);
  }

  public static CookingProgress ValidateCooking(CookingProgress value, string account)
  {
   if (value == null || string.IsNullOrEmpty(account) || value.Schema != 1 || value.Account != account || value.ConfirmedTotal < 0 ||
       (value.State != "idle" && value.State != "pending" && value.State != "confirmed" && value.State != "rejected" && value.State != "reconciled") ||
       (value.Pending && (value.Count < 1 || value.Count > 1000 || value.Recipe < 1 || value.ResultItem < 1 || string.IsNullOrEmpty(value.Token) || value.SubmittedTicks <= 0)))
    throw new InvalidOperationException("Cooking journal identity mismatch");
   return value;
  }

  public static SalesProgress ValidateSales(SalesProgress value, string account)
  {
   if (value == null || string.IsNullOrEmpty(account))
    throw new InvalidOperationException("Territory sale journal identity mismatch");
   SurplusSales.Validate(value, account);
   return value;
  }

  public static SaffronJournal ValidateSaffron(SaffronJournal value, string account)
  {
   if (value == null || string.IsNullOrEmpty(account) || value.Account != account ||
       value.Pending == null || value.State == null || value.Reason == null || value.Stocks == null || value.WorkState == null)
    throw new InvalidOperationException("藏红花上次操作身份不匹配，未继续执行");
   return value;
  }

  private static void ValidateCompleteJsonObject(byte[] bytes)
  {
   int offset = bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? 3 : 0;
   string text = new UTF8Encoding(false, true).GetString(bytes, offset, bytes.Length - offset);
   int i = 0;
   while (i < text.Length && IsJsonWhitespace(text[i])) i++;
   if (i >= text.Length || text[i] != '{')
    throw new InvalidDataException("JSON root is not an object");
   var expectedClosers = new System.Collections.Generic.Stack<char>();
   bool inString = false, escaped = false;
   for (; i < text.Length; i++)
   {
    char ch = text[i];
    if (ch == '\0') throw new InvalidDataException("Invalid NUL byte in JSON");
    if (inString)
    {
     if (escaped) { escaped = false; continue; }
     if (ch == '\\') { escaped = true; continue; }
     if (ch == '"') { inString = false; continue; }
     if (ch < 0x20) throw new InvalidDataException("Invalid control character in JSON string");
     continue;
    }
    if (ch == '"') { inString = true; continue; }
    if (ch == '{') { expectedClosers.Push('}'); continue; }
    if (ch == '[') { expectedClosers.Push(']'); continue; }
    if (ch == '}' || ch == ']')
    {
     if (expectedClosers.Count == 0 || expectedClosers.Pop() != ch)
      throw new InvalidDataException("Mismatched JSON delimiter");
     if (expectedClosers.Count == 0) { i++; break; }
    }
   }
   if (inString || expectedClosers.Count != 0)
    throw new InvalidDataException("Truncated JSON object");
   while (i < text.Length)
   {
    if (!IsJsonWhitespace(text[i])) throw new InvalidDataException("Trailing data after JSON object");
    i++;
   }
  }

  private static bool IsJsonWhitespace(char ch) => ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n';

  private static bool IsCorruptionException(Exception error)
  {
   for (var current = error; current != null; current = current.InnerException)
   {
    if (current is SerializationException || current is XmlException || current is InvalidDataException ||
        current is FormatException || current is DecoderFallbackException || current is ArgumentException ||
        current is InvalidOperationException)
     return true;
   }
   return false;
  }

  private static string QuarantineCorruptFile(string path)
  {
   var directory = Path.GetDirectoryName(path);
   if (string.IsNullOrEmpty(directory)) return "";
   var quarantineDir = Path.Combine(directory, "corrupt-journals");
   var stamp = DateTime.UtcNow.ToString("yyyyMMdd-HHmmssfff") + "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
   var target = Path.Combine(quarantineDir, stamp + "-" + Path.GetFileName(path));
   try
   {
    Directory.CreateDirectory(quarantineDir);
    try
    {
     File.Move(path, target);
    }
    catch (Exception moveError) when (moveError is IOException || moveError is UnauthorizedAccessException)
    {
     File.Copy(path, target, true);
    }
    PruneQuarantine(quarantineDir);
    return target;
   }
   catch (IOException)
   {
    return "";
   }
   catch (UnauthorizedAccessException)
   {
    return "";
   }
  }

  private static void PruneQuarantine(string quarantineDir)
  {
   try
   {
    var files = new DirectoryInfo(quarantineDir).GetFiles()
     .OrderByDescending(file => file.LastWriteTimeUtc)
     .ThenByDescending(file => file.Name, StringComparer.Ordinal)
     .Skip(MaxQuarantinedFiles)
     .ToArray();
    foreach (var file in files)
    {
     try { file.Delete(); }
     catch (IOException) { }
     catch (UnauthorizedAccessException) { }
    }
   }
   catch (IOException) { }
   catch (UnauthorizedAccessException) { }
  }
 }
}
