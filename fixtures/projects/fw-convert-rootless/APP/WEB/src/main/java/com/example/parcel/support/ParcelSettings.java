package com.example.parcel.support;

/** Plain class, carried by the conversion. Bean parcelSettings: properties from parcel.properties. */
public class ParcelSettings {
    private String depot;
    private int maxWeight;

    public void setDepot(String depot) {
        this.depot = depot;
    }

    public void setMaxWeight(int maxWeight) {
        this.maxWeight = maxWeight;
    }

    public String getDepot() {
        return depot;
    }

    public int getMaxWeight() {
        return maxWeight;
    }
}
