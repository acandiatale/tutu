package com.example.parcel.util;

/** Plain utility, carried by the conversion. */
public final class WeightUtil {

    private WeightUtil() {
    }

    public static int toGrams(double kilograms) {
        return (int) Math.round(kilograms * 1000);
    }
}
