package com.example.travel.support;

/** The seats of one departure; made by SeatPoolFactoryBean. */
public class SeatPool {

    private final int size;

    public SeatPool(int size) {
        this.size = size;
    }

    public String getSize() {
        return String.valueOf(size);
    }
}
