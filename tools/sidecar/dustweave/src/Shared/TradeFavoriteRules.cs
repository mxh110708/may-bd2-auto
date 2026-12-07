namespace BD2Daily
{
    public static class TradeFavoriteRules
    {
        // A favorite marks interest, not an unlimited purchase quantity. Both
        // planning and native confirmation use this finite-material contract.
        // Potions belong to the separately configured, target-based refill.
        public static bool CanBuyFullStock(long productType, long noBargain, bool unlimited)
        {
            return productType == 5 && noBargain == 0 && !unlimited;
        }
    }
}
