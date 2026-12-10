package com.example.travel.support;

import java.util.List;

/** Books trips; bean bookingService of context-booking.xml. */
public class BookingService {

    private MailNotifier notifier;
    private FareCalculator fareCalculator;
    private List<String> cabinClasses;
    private SeatPool seatPool;

    public void setNotifier(MailNotifier notifier) {
        this.notifier = notifier;
    }

    public MailNotifier getNotifier() {
        return notifier;
    }

    public void setFareCalculator(FareCalculator fareCalculator) {
        this.fareCalculator = fareCalculator;
    }

    public FareCalculator getFareCalculator() {
        return fareCalculator;
    }

    public void setCabinClasses(List<String> cabinClasses) {
        this.cabinClasses = cabinClasses;
    }

    public String getCabinClasses() {
        return String.valueOf(cabinClasses);
    }

    public void setSeatPool(SeatPool seatPool) {
        this.seatPool = seatPool;
    }

    public SeatPool getSeatPool() {
        return seatPool;
    }
}
