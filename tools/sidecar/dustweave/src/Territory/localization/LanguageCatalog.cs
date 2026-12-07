using BD2.LocalLocalization;

namespace BD2Territory.Localization;

public sealed class LanguageCatalog
{
    private readonly ToolLanguageCatalog core;
    public string Language => core.Language;
    public LanguageCatalog(string? language = null) => core = new(typeof(LanguageCatalog).Assembly, language);
    public static string Normalize(string? language) => ToolLanguageCatalog.Normalize(language);
    public void Select(string language) => core.Select(language);
    public static Dictionary<string, string> Read(string language) => ToolLanguageCatalog.Read(typeof(LanguageCatalog).Assembly, language);
    public string Text(string source) => core.Text(source);
}

public static class LanguagePreference
{
    public static string Read(string root) => ToolLanguagePreference.Read(root);
    public static void Save(string root, string language) => ToolLanguagePreference.Save(root, language);
}
