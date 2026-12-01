package com.example.billing.domain;

import java.math.BigDecimal;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;

/** One invoice of the billing service. */
@JsonIgnoreProperties(ignoreUnknown = true)
public class Invoice {

    @JsonProperty("invoice_no")
    private String number;

    private BigDecimal amount;

    public Invoice() {
    }

    public Invoice(String number, BigDecimal amount) {
        this.number = number;
        this.amount = amount;
    }

    public String getNumber() {
        return number;
    }

    public void setNumber(String number) {
        this.number = number;
    }

    public BigDecimal getAmount() {
        return amount;
    }

    public void setAmount(BigDecimal amount) {
        this.amount = amount;
    }
}
