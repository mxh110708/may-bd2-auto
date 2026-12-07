using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.Json;

namespace BD2.LocalLocalization;

/// <summary>Shared source-message catalog for built-in tools. Automation snapshots remain
/// language-neutral evidence; translation happens only when text is presented.</summary>
internal sealed class ToolLanguageCatalog
{
    private sealed record CatalogData(Dictionary<string, string> English, Dictionary<char, string[]> ByFirstChar);

    private static readonly ConcurrentDictionary<Assembly, CatalogData> Catalogs = new();
    private readonly Assembly assembly;
    private readonly Dictionary<string, string> cache = new(StringComparer.Ordinal);

    public string Language { get; private set; }

    public ToolLanguageCatalog(Assembly assembly, string? language = null)
    {
        this.assembly = assembly;
        Language = Normalize(language ?? AppDomain.CurrentDomain.GetData("BD2Daily.HostedLanguage") as string);
    }

    public static string Normalize(string? language) =>
        language is "zh-CN" or "en-US" ||
        (language == "zh-TW" && AppDomain.CurrentDomain.GetData("BD2Daily.TraditionalText") is Func<string, string>)
            ? language!
            : CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh" ? "zh-CN" : "en-US";

    public void Select(string? language)
    {
        Language = Normalize(language ?? AppDomain.CurrentDomain.GetData("BD2Daily.HostedLanguage") as string);
        cache.Clear();
    }

    public static Dictionary<string, string> Read(Assembly assembly, string language)
    {
        using var stream = assembly.GetManifestResourceStream("Locale." + language + ".json")
            ?? throw new InvalidOperationException("Missing language catalog: " + language);
        return JsonSerializer.Deserialize<Dictionary<string, string>>(stream)
            ?? throw new InvalidOperationException("Empty language catalog");
    }

    private CatalogData Data() => Catalogs.GetOrAdd(assembly, static asm =>
    {
        var english = Read(asm, "en-US");
        var byFirstChar = english.Keys
            .Where(k => k.Length > 0)
            .GroupBy(k => k[0])
            .ToDictionary(g => g.Key, g => g.OrderByDescending(k => k.Length).ToArray());
        return new CatalogData(english, byFirstChar);
    });

    private static string Display(string template, string language) =>
        AppDomain.CurrentDomain.GetData("BD2Daily.GameText") is Func<string, string, string> terms
            ? terms(template, language)
            : template;

    private string ReplaceFragments(string source, CatalogData data)
    {
        StringBuilder? sb = null;
        int i = 0;
        var span = source.AsSpan();
        while (i < source.Length)
        {
            string? matched = null;
            if (data.ByFirstChar.TryGetValue(source[i], out var candidates))
            {
                var remaining = span.Slice(i);
                for (int c = 0; c < candidates.Length; c++)
                {
                    var key = candidates[c];
                    if (key.Length <= remaining.Length && remaining.StartsWith(key.AsSpan(), StringComparison.Ordinal))
                    {
                        matched = key;
                        break;
                    }
                }
            }
            if (matched != null)
            {
                sb ??= new StringBuilder(source.Length + 32).Append(source, 0, i);
                sb.Append(Display(data.English[matched], Language));
                i += matched.Length;
            }
            else
            {
                sb?.Append(source[i]);
                i++;
            }
        }
        return sb == null ? source : sb.ToString();
    }

    public string Text(string source)
    {
        if (Language == "zh-TW" && AppDomain.CurrentDomain.GetData("BD2Daily.TraditionalText") is Func<string, string> traditional)
            return traditional(source);
        if (string.IsNullOrEmpty(source))
            return source;
        var data = Data();
        if (Language == "zh-CN")
            return data.English.ContainsKey(source) ? Display(source, Language) : source;
        if (data.English.TryGetValue(source, out var exact))
            return Display(exact, Language);
        if (cache.TryGetValue(source, out var translated))
            return translated;
        // Longest literal wins in one pass. Never recursively translate the result or change evidence files.
        translated = ReplaceFragments(source, data);
        if (cache.Count >= 512)
            cache.Clear();
        cache[source] = translated;
        return translated;
    }
}

/// <summary>UI language is saved separately so switching never changes a running command or its lease.</summary>
internal static class ToolLanguagePreference
{
    public static string Read(string root)
    {
        // The shared desktop host owns only this window's UI locale, not standalone preferences.
        if (AppDomain.CurrentDomain.GetData("BD2Daily.HostedLanguage") is string hosted && hosted is "zh-CN" or "zh-TW" or "en-US")
            return hosted;
        try
        {
            return ToolLanguageCatalog.Normalize(
                JsonSerializer.Deserialize<Preference>(File.ReadAllText(Path.Combine(root, "language.json")))?.Language);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
        {
            return ToolLanguageCatalog.Normalize(null);
        }
    }

    public static void Save(string root, string language)
    {
        if (AppDomain.CurrentDomain.GetData("BD2Daily.HostedLanguage") is string hosted && hosted is "zh-CN" or "zh-TW" or "en-US")
            return;
        Directory.CreateDirectory(root);
        var path = Path.Combine(root, "language.json");
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temporary, JsonSerializer.Serialize(new Preference { Language = ToolLanguageCatalog.Normalize(language) }));
            File.Move(temporary, path, true);
        }
        finally
        {
            if (File.Exists(temporary))
                File.Delete(temporary);
        }
    }

    private sealed class Preference
    {
        public string? Language { get; set; }
    }
}
