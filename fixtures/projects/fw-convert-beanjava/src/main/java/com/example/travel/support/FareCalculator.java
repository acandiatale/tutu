package com.example.travel.support;

/** Computes fares; bean fareCalculator of context-common.xml (constructor and setter). */
public class FareCalculator {

    private final String currency;
    private double rate = 1.0;

    public FareCalculator(String currency) {
        this.currency = currency;
    }

    public void setRate(double rate) {
        this.rate = rate;
    }

    public String getCurrency() {
        return currency;
    }

    public String getRate() {
        return String.valueOf(rate);
    }

    public long fare(long base) {
        return Math.round(base * rate);
    }
}
