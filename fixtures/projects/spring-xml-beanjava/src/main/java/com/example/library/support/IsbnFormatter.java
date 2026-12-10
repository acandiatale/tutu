package com.example.library.support;

/** Writes an ISBN in groups; configured in services.xml. */
public class IsbnFormatter {

    private String separator = " ";

    public void setSeparator(String separator) {
        this.separator = separator;
    }

    public String getSeparator() {
        return separator;
    }

    public String format(String isbn) {
        if (isbn == null || isbn.length() < 4) {
            return isbn;
        }
        return isbn.substring(0, 3) + separator + isbn.substring(3);
    }
}
