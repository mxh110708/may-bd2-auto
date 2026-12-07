using System.Security.Cryptography;
using System.Text.Json;

namespace Dustweave.LastNight;

// Byte-for-byte legacy JSON key, without walking the entire costume inventory
// or allocating a JSON object graph per candidate. Existing checkpoints keep
// their identities, tie ordering and visited history across this optimization.
internal sealed class LastNightCombatKeyWriter(LastNightInputs inputs) : IDisposable
{
    readonly Dictionary<long,long> owners=inputs.Costumes.ToDictionary(c=>c.Id,c=>c.Character);
    readonly HashSet<long> front=new();
    readonly MemoryStream bytes=new(8192);
    readonly List<LastNightLoadout> loads=new(20);
    internal string Key(LastNightPlan plan)
    {
        front.Clear();loads.Clear();bytes.SetLength(0);bytes.Position=0;
        foreach(long id in plan.Fighters)if(owners.TryGetValue(id,out long character))front.Add(character);
        foreach(var load in plan.Loadouts)if(front.Contains(load.Character))loads.Add(load);
        loads.Sort((a,b)=>a.Character.CompareTo(b.Character));
        using(var writer=new Utf8JsonWriter(bytes))
        {
            writer.WriteStartObject();writer.WriteStartArray("Fighters");
            foreach(long id in plan.Fighters)writer.WriteNumberValue(id);
            writer.WriteEndArray();writer.WriteStartArray("Loadouts");
            foreach(var load in loads)
            {
                writer.WriteStartObject();writer.WriteNumber("Character",load.Character);
                writer.WriteNumber("ConnectPotentialCostume",load.ConnectPotentialCostume);writer.WriteStartArray("Equipment");
                foreach(long id in load.Equipment)writer.WriteNumberValue(id);
                writer.WriteEndArray();writer.WriteEndObject();
            }
            writer.WriteEndArray();writer.WriteEndObject();
        }
        return Convert.ToHexString(SHA256.HashData(bytes.GetBuffer().AsSpan(0,checked((int)bytes.Length))));
    }
    public void Dispose()=>bytes.Dispose();
}
