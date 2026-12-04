def product_sku(product_id):
    return f"FS-{product_id:06d}"


def variant_sku(product_id, variant_id):
    return f"{product_sku(product_id)}-V{variant_id:06d}"
