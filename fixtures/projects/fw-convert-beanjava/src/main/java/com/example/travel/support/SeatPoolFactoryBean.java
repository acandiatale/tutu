package com.example.travel.support;

import org.springframework.beans.factory.FactoryBean;

/** Makes the bean seatPool of context-booking.xml: the bean is the SeatPool, "&seatPool" is this factory. */
public class SeatPoolFactoryBean implements FactoryBean<SeatPool> {

    private int size;

    public void setSize(int size) {
        this.size = size;
    }

    @Override
    public SeatPool getObject() {
        return new SeatPool(size);
    }

    @Override
    public Class<?> getObjectType() {
        return SeatPool.class;
    }
}
