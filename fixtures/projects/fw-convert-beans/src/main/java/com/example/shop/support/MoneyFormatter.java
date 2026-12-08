package com.example.shop.support;

import java.math.BigDecimal;

/** Inner bean of orderCalculator. */
public class MoneyFormatter {
    private String symbol = "?";

    public void setSymbol(String symbol) { this.symbol = symbol; }
    public String getSymbol() { return symbol; }

    public String format(BigDecimal v) {
        return symbol + " " + v.toPlainString();
    }
}
