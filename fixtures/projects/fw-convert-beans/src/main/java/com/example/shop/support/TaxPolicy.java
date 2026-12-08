package com.example.shop.support;

/** B-ctor: constructor-arg by index and by type. */
public class TaxPolicy {
    private final double rate;
    private final String region;

    public TaxPolicy(double rate, String region) {
        this.rate = rate;
        this.region = region;
    }

    public double getRate() { return rate; }
    public String getRegion() { return region; }
}
