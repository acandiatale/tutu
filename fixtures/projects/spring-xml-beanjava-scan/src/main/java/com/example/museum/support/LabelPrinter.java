package com.example.museum.support;

/** Prints a label; the one <bean> of applicationContext.xml. */
public class LabelPrinter {

    private String frame = "";

    public void setFrame(String frame) {
        this.frame = frame;
    }

    public String print(String text) {
        return frame + text + frame;
    }
}
