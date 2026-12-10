package com.example.travel.support;

/** Takes the seat pool's factory itself; bean seatChecker of context-booking.xml. */
public class SeatChecker {

    private Object factory;

    public void setFactory(Object factory) {
        this.factory = factory;
    }

    public String getFactoryClass() {
        return factory == null ? "" : factory.getClass().getSimpleName();
    }
}
