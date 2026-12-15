package com.example.parcel.support;

/** Plain class, carried by the conversion. Bean trackingFormatter: property prefix. */
public class TrackingFormatter {
    private String prefix = "PCL";

    public void setPrefix(String prefix) {
        this.prefix = prefix;
    }

    public String format(long number) {
        return prefix + "-" + String.format("%06d", number);
    }
}
