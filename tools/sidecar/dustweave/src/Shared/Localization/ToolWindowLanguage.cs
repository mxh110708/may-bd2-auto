using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;

namespace BD2.LocalLocalization;

/// <summary>Shared WPF presentation adapter; preserves source text for reversible live switching.
/// Listeners are detached when controls leave the visual tree (including regenerated board cells).</summary>
internal sealed class ToolWindowLanguage : IDisposable
{
    private static readonly ConditionalWeakTable<FrameworkElement, ToolWindowLanguage> Scopes = new();
    private static readonly DependencyProperty OwnerProperty = DependencyProperty.RegisterAttached(
        "Owner",
        typeof(ToolWindowLanguage),
        typeof(ToolWindowLanguage));

    static ToolWindowLanguage()
    {
        // Loaded/Unloaded are direct routed events; a handler on the Window cannot observe child controls.
        EventManager.RegisterClassHandler(typeof(FrameworkElement), FrameworkElement.LoadedEvent, new RoutedEventHandler((_, e) =>
        {
            if (e.OriginalSource is FrameworkElement element && FindScope(element) is { } owner)
                owner.Attach(element);
        }));
        EventManager.RegisterClassHandler(typeof(FrameworkElement), FrameworkElement.UnloadedEvent, new RoutedEventHandler((_, e) =>
        {
            if (e.OriginalSource is DependencyObject node && node.GetValue(OwnerProperty) is ToolWindowLanguage owner)
                owner.Detach(node);
        }));
    }

    private static ToolWindowLanguage? FindScope(FrameworkElement element)
    {
        for (DependencyObject? node = element;
             node != null;
             node = LogicalTreeHelper.GetParent(node) ?? (node is Visual ? VisualTreeHelper.GetParent(node) : null))
        {
            if (node is FrameworkElement root && Scopes.TryGetValue(root, out var owner))
                return owner;
        }
        return null;
    }

    private readonly FrameworkElement root;
    private readonly Func<string, string> translate;
    private readonly Action<string> selectLanguage;
    private readonly Func<string> getLanguage;
    private readonly Func<DependencyObject, bool>? shouldSkip;
    private readonly Dictionary<DependencyObject, List<Target>> targets = new();

    public ToolWindowLanguage(
        FrameworkElement root,
        Func<string, string> translate,
        Action<string> selectLanguage,
        Func<string> getLanguage,
        Func<DependencyObject, bool>? shouldSkip = null)
    {
        this.root = root;
        this.translate = translate;
        this.selectLanguage = selectLanguage;
        this.getLanguage = getLanguage;
        this.shouldSkip = shouldSkip;
        Scopes.Add(root, this);
        if (root is Window)
            Watch(root, Window.TitleProperty);
        Walk(root);
    }

    public int TrackedControlCount => targets.Count;
    public void Include(DependencyObject node) => Walk(node);

    public void Forget(DependencyObject node)
    {
        foreach (var child in LogicalTreeHelper.GetChildren(node).OfType<DependencyObject>().ToArray())
            Forget(child);
        Detach(node);
    }

    private void Walk(DependencyObject node)
    {
        Attach(node);
        foreach (var child in LogicalTreeHelper.GetChildren(node).OfType<DependencyObject>())
            Walk(child);
    }

    private void Detach(DependencyObject node)
    {
        if (targets.Remove(node, out var entries))
            foreach (var entry in entries)
                entry.Dispose();
        node.ClearValue(OwnerProperty);
    }

    private void Attach(DependencyObject node)
    {
        // Template text inherits its control's translated content. Do not override a binding.
        if (node is FrameworkElement element && (element.TemplatedParent != null || element.Tag as string == "literal"))
            return;
        if (shouldSkip != null && shouldSkip(node))
            return;
        if (node is TextBlock)
            Watch(node, TextBlock.TextProperty);
        if (node is ContentControl)
            Watch(node, ContentControl.ContentProperty);
        if (node is HeaderedContentControl)
            Watch(node, HeaderedContentControl.HeaderProperty);
        if (node is FrameworkElement)
        {
            Watch(node, FrameworkElement.ToolTipProperty);
            Watch(node, AutomationProperties.NameProperty);
        }
    }

    private void Watch(DependencyObject node, DependencyProperty property)
    {
        if (node.GetValue(property) is not string)
            return;
        if (!targets.TryGetValue(node, out var entries))
        {
            targets[node] = entries = new();
            node.SetValue(OwnerProperty, this);
        }
        if (entries.Any(e => e.Property == property))
            return;
        var target = new Target(node, property, translate);
        entries.Add(target);
        target.Render();
    }

    public void Select(string language)
    {
        selectLanguage(language);
        foreach (var entry in targets.Values.SelectMany(v => v).ToArray())
            entry.Render();
        root.Language = XmlLanguage.GetLanguage(getLanguage());
    }

    public void Dispose()
    {
        Scopes.Remove(root);
        foreach (var node in targets.Keys.ToArray())
            Detach(node);
    }

    private sealed class Target : IDisposable
    {
        private readonly DependencyObject node;
        private readonly Func<string, string> translate;
        private readonly DependencyPropertyDescriptor descriptor;
        private string source;
        private bool rendering;

        public DependencyProperty Property { get; }

        public Target(DependencyObject node, DependencyProperty property, Func<string, string> translate)
        {
            this.node = node;
            Property = property;
            this.translate = translate;
            source = (string)node.GetValue(property);
            descriptor = DependencyPropertyDescriptor.FromProperty(property, node.GetType());
            descriptor.AddValueChanged(node, Changed);
        }

        private void Changed(object? sender, EventArgs e)
        {
            if (rendering || node.GetValue(Property) is not string value)
                return;
            source = value;
            Render();
        }

        public void Render()
        {
            rendering = true;
            try
            {
                node.SetCurrentValue(Property, translate(source));
            }
            finally
            {
                rendering = false;
            }
        }

        public void Dispose() => descriptor.RemoveValueChanged(node, Changed);
    }
}
