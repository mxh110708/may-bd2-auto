using System.Security.Cryptography;
using System.Text.Json;

namespace Dustweave.LastNight;

/// <summary>Extract the exact embedded owned kernel by content identity. Never
/// load an arbitrary DLL from a user's calculation directory or an old version.</summary>
public static class LastNightNativeLibrary
{
    public const string ExpectedSha256="368272e5d08dae2a9aa50a82c8e273e45eed695ebba1a8d285b36224c6e85d27";
    static readonly object Gate=new();
    public static string Ensure(string dataRoot)
    {
        lock(Gate)
        {
            using var receipt=typeof(LastNightNativeLibrary).Assembly.GetManifestResourceStream("Dustweave.lastnight.build.json")
                ?? throw new IOException("lastnight.kernel_missing");
            using var json=JsonDocument.Parse(receipt);
            string hash=json.RootElement.GetProperty("sha256").GetString()!;
            if(hash!=ExpectedSha256||json.RootElement.GetProperty("abi").GetInt32()!=LastNightNativeKernel.AbiVersion)
                throw new InvalidDataException("lastnight.kernel_abi_changed");
            string directory=Path.Combine(Path.GetFullPath(dataRoot),"native","lastnight",hash);
            string path=Path.Combine(directory,"dustweave-lastnight.dll");
            bool Valid()
            {
                if(!File.Exists(path))return false;
                using var stream=File.OpenRead(path);
                return Convert.ToHexString(SHA256.HashData(stream)).Equals(hash,StringComparison.OrdinalIgnoreCase);
            }
            if(Valid())return path;
            using var source=typeof(LastNightNativeLibrary).Assembly.GetManifestResourceStream("Dustweave.lastnight.dll")
                ?? throw new IOException("lastnight.kernel_missing");
            Directory.CreateDirectory(directory);
            string temporary=path+"."+Guid.NewGuid().ToString("N")+".tmp";
            try
            {
                using(var output=new FileStream(temporary,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                {source.CopyTo(output);output.Flush(true);}
                using(var verify=File.OpenRead(temporary))
                    if(!Convert.ToHexString(SHA256.HashData(verify)).Equals(hash,StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("lastnight.kernel_invalid");
                if(File.Exists(path))File.Replace(temporary,path,null);else File.Move(temporary,path);
                if(!Valid())throw new IOException("lastnight.kernel_invalid");
                return path;
            }
            finally{if(File.Exists(temporary))File.Delete(temporary);}
        }
    }
}

