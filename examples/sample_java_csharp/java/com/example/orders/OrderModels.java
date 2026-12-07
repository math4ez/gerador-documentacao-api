package com.example.orders;

import jakarta.persistence.*;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import org.springframework.data.jpa.repository.JpaRepository;

record OrderRequest(@NotNull Long customerId, @NotBlank String item, int quantity) {}
record OrderResponse(Long id, String status) {}

@Entity
@Table(name = "orders")
class OrderEntity {
    @Id private Long id;
    @Column(name = "customer_id", nullable = false) private Long customerId;
    private String status;
}

interface OrderRepository extends JpaRepository<OrderEntity, Long> {}
