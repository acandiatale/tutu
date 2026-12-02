package com.example.orders.batch;

import java.time.LocalDate;

/** Nightly batch entry point. */
public class NightlyJob {
    public static void main(String[] args) {
        System.out.println("nightly job for " + LocalDate.now());
    }
}
