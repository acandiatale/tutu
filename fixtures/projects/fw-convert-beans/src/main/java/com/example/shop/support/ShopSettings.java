package com.example.shop.support;

import java.util.List;
import java.util.Map;
import java.util.Properties;

/** B-values: value properties, ${...} placeholder, list / map / props, p: namespace. */
public class ShopSettings {
    private String shopName;
    private int maxItems;
    private String currency;
    private List<String> channels;
    private Map<String, Integer> limits;
    private Properties flags;

    public String getShopName() { return shopName; }
    public void setShopName(String shopName) { this.shopName = shopName; }
    public int getMaxItems() { return maxItems; }
    public void setMaxItems(int maxItems) { this.maxItems = maxItems; }
    public String getCurrency() { return currency; }
    public void setCurrency(String currency) { this.currency = currency; }
    public List<String> getChannels() { return channels; }
    public void setChannels(List<String> channels) { this.channels = channels; }
    public Map<String, Integer> getLimits() { return limits; }
    public void setLimits(Map<String, Integer> limits) { this.limits = limits; }
    public Properties getFlags() { return flags; }
    public void setFlags(Properties flags) { this.flags = flags; }
}
