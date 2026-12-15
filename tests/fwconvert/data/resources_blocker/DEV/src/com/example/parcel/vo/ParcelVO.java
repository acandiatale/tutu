package com.example.parcel.vo;

/** Plain value object, carried by the conversion. */
public class ParcelVO {
    private String parcelNo;
    private int grams;

    public String getParcelNo() {
        return parcelNo;
    }

    public void setParcelNo(String parcelNo) {
        this.parcelNo = parcelNo;
    }

    public int getGrams() {
        return grams;
    }

    public void setGrams(int grams) {
        this.grams = grams;
    }
}
