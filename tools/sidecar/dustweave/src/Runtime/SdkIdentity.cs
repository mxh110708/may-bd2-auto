using System;
using System.Globalization;
using Neo.Unity.Neon;
namespace BD2Daily.Runtime
{
    internal static class SdkIdentity
    {
        private static long cachedMemberId;
        private static string cachedAccountKey;
        // Auth is an exception-caching Lazy<T>. Even a null check invokes its factory.
        internal static bool TryRead(out string accountKey)
        {
            accountKey = "";
            if (!NeonSdk.IsInitialized) return false;
            var auth = NeonSdk.Auth;
            var member = auth == null ? null : auth.LoggedMember;
            if (member != null)
            {
                long id = member.MemberId;
                if (id > 0 && id == cachedMemberId && cachedAccountKey != null) accountKey = cachedAccountKey;
                else
                {
                    accountKey = DailyIdentity.MemberKey(id.ToString(CultureInfo.InvariantCulture));
                    cachedMemberId = id;
                    cachedAccountKey = accountKey;
                }
            }
            return true;
        }
    }
}
